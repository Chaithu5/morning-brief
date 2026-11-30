"""Deterministic curation (no LLM): score -> cluster into stories -> must-read / radar / also.

Ideas borrowed from open-source pipelines:
  * word-boundary signal matching and severity tiers   (IntelMon-News, secnews-scraper)
  * same-CVE collapse; different CVE ids never merge   (secnews-scraper)
  * story clusters ranked up by multi-source coverage  (Herald, daybrief)
  * articles already sent are never offered again      (tech-digest, infonih)
"""

import math
import re
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from curated_news.catalog import Catalog, Signal

MAX_POSITIVE_BOOST = 12.0
_WORD_RE = re.compile(r"[a-z0-9]+")
_CVE_RE = re.compile(r"CVE-\d{4}-\d{4,}", re.I)
_STOP = {"the", "a", "an", "of", "to", "in", "on", "for", "and", "is", "as", "at", "by", "with", "from", "how", "why", "what"}
NO_TIER = 9
_RELEASE_NOTE = re.compile(r"^[\w\-. ]{1,40}\s+v?\d+\.\d+(\.\d+)*(\s|$)")  # 'sqlite-utils 4.2.2' is a changelog, not news
# Newsletters and roundups ("Bug Bytes #242", "[tl;dr sec] #301", "Week in review") mention critical bugs without being one
_ROUNDUP = re.compile(r"\b(bug bytes|newsletter|week in review|this week in|roundup|round-up|recap)\b|(^|\s)#\d{2,}\b", re.I)
_CLICKBAIT = re.compile(r"!|\b(you won'?t believe|shocking|jaw-dropping|here'?s why|must[- ]see|mind-blowing)\b", re.I)
_CAP_WORD = re.compile(r"\b[A-Z][A-Za-z0-9&'\u2019-]{3,}\b")
_TOPIC_STOP = {w.lower() for w in (
    "India", "Indian", "Indians", "This", "That", "What", "When", "Why", "How", "After", "Over", "With", "From", "Will", "Says",
    "Check", "Details", "Live", "Updates", "Update", "Latest", "Today", "News", "Stocks", "Stock", "Shares", "Share", "Market",
    "Markets", "Price", "Prices", "First", "Here", "Your", "Know", "More", "Best", "Top", "Report", "Reports", "Week", "Month",
    "Year", "Crore", "Sensex", "Nifty", "Bank", "Govt", "Government", "Minister", "Chief", "Amid", "Ahead", "Into",
)}
MAX_MORE = 300


@dataclass(frozen=True)
class Candidate:
    article_id: int
    source_id: str
    source_name: str
    category: str
    title: str
    summary: str
    url: str
    published_at: datetime
    score: float
    tier: int                     # 1 red .. 3 yellow, NO_TIER when no signal matched
    reasons: tuple[str, ...]      # signal labels, e.g. ("Exploited", "India")


@dataclass(frozen=True)
class Story:
    lead: Candidate
    sources: tuple[str, ...]      # distinct source names, lead's first
    source_ids: frozenset[str]
    score: float
    tier: int
    reasons: tuple[str, ...]


@dataclass
class Digest:
    must_read: list[Story]
    radar: dict[str, list[Story]]  # group id -> stories (ordered)
    also: list[Story]
    more: list[Story] | None = None   # everything else that qualified (Mini App only; not "sent")
    scanned_articles: int = 0
    scanned_sources: int = 0

    def shown(self):
        """Yield (story, section, rank) for everything the digest displays."""
        rank = 0
        for s in self.must_read:
            rank += 1
            yield s, "must_read", rank
        for stories in self.radar.values():
            for s in stories:
                rank += 1
                yield s, "radar", rank
        for s in self.also:
            rank += 1
            yield s, "also", rank


# ---------------------------------------------------------------- signals & scoring
@lru_cache(maxsize=4096)
def _term_re(term: str) -> re.Pattern:
    return re.compile(rf"\b{re.escape(term.lower())}\b")


def match_signals(
    text: str, catalog: Catalog, category: str | None = None, title: str | None = None
) -> tuple[float, list[Signal]]:
    """Return (boost points, matched positive signals sorted strongest first)."""
    hay = text.lower()
    head = hay if title is None else title.lower()
    hits = [
        s for s in catalog.signals
        if (not s.only_in or category is None or category in s.only_in)
        and any(_term_re(t).search(head if s.title_only else hay) for t in s.terms)
    ]
    positive = sorted((s for s in hits if s.boost > 0), key=lambda s: -s.boost)
    points = min(sum(s.boost for s in positive), MAX_POSITIVE_BOOST)
    points += sum(s.boost for s in hits if s.boost < 0)
    return points, positive


def score_article(*, base: float, age_hours: float, half_life: float, points: float) -> float:
    freshness = math.pow(0.5, max(age_hours, 0.0) / half_life)
    return max(base + points, 0.0) * freshness


def keyword_points(text: str, catalog: Catalog) -> float:
    return match_signals(text, catalog)[0]


def load_candidates(
    conn: sqlite3.Connection,
    catalog: Catalog,
    now: datetime,
    window_hours: float,
    exclude_sent: bool = True,
) -> list[Candidate]:
    widest = max([window_hours] + [c.window_hours or 0 for c in catalog.categories.values()])
    cutoff = (now - timedelta(hours=widest)).astimezone(timezone.utc).isoformat(timespec="seconds")
    sent_clause = (
        "AND a.id NOT IN (SELECT di.article_id FROM digest_items di "
        "JOIN digests d ON d.id = di.digest_id WHERE d.status = 'sent')"
        if exclude_sent else ""
    )
    rows = conn.execute(
        f"""SELECT a.id, a.source_id, s.name AS source_name, s.category, s.weight,
                   a.title, a.summary, a.url, a.published_at
            FROM articles a JOIN sources s ON s.id = a.source_id
            WHERE s.enabled = 1 AND a.published_at >= ? {sent_clause}""",
        (cutoff,),
    ).fetchall()
    out = []
    for r in rows:
        cat = catalog.categories.get(r["category"])
        if cat is None:
            continue
        published = datetime.fromisoformat(r["published_at"])
        age_h = (now - published).total_seconds() / 3600
        if age_h > (cat.window_hours or window_hours):
            continue
        points, hits = match_signals(f"{r['title']} {r['summary']}", catalog, r["category"], r["title"])
        if _ROUNDUP.search(r["title"]):
            hits = []  # still eligible on its own merit, but never urgent and never wearing an alarm chip
        if _CLICKBAIT.search(r["title"]):
            points -= 4  # trusted outlets rarely shout; when a headline does, it's usually bait
        if _RELEASE_NOTE.search(r["title"]):
            points -= 6
        if len(r["summary"]) >= 60 and not r["summary"].lower().startswith(r["title"].lower()[:40]):
            points += 1  # a 20-minute read favours items that come with a usable summary
        score = score_article(
            base=cat.weight * r["weight"], age_hours=age_h, half_life=cat.half_life_hours, points=points
        )
        tiers = [s.tier for s in hits if s.tier > 0]
        out.append(Candidate(
            r["id"], r["source_id"], r["source_name"], r["category"], r["title"], r["summary"],
            r["url"], published, score,
            min(tiers) if tiers else NO_TIER,
            tuple(s.label for s in hits),
        ))
    return out


# ---------------------------------------------------------------- clustering
def _tokens(title: str) -> frozenset[str]:
    return frozenset(w for w in _WORD_RE.findall(title.lower()) if w not in _STOP and len(w) > 1)


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _same_story(a: Candidate, b: Candidate, ta: frozenset[str], tb: frozenset[str], threshold: float) -> bool:
    ca, cb = {m.upper() for m in _CVE_RE.findall(a.title)}, {m.upper() for m in _CVE_RE.findall(b.title)}
    if ca and cb:  # explicit CVE ids decide: same id merges, different ids never merge
        return bool(ca & cb)
    if _jaccard(ta, tb) >= threshold:
        return True
    shared = len(ta & tb)  # shared-specifics rescue: same event worded differently by two outlets
    return shared >= 5 and shared / min(len(ta), len(tb)) >= 0.6


def cluster_stories(candidates: list[Candidate], catalog: Catalog) -> list[Story]:
    """Group the same story across outlets; more independent coverage => higher rank."""
    cfg = catalog.digest
    ordered = sorted(candidates, key=lambda c: (-c.score, c.article_id))  # deterministic
    groups: list[list[Candidate]] = []
    lead_tokens: list[frozenset[str]] = []
    index: dict[str, list[int]] = defaultdict(list)
    for c in ordered:
        toks = _tokens(c.title)
        shared = Counter(i for w in toks for i in index[w])
        target = None
        for i, n in sorted(shared.items(), key=lambda kv: (-kv[1], kv[0])):
            if n >= 2 and _same_story(c, groups[i][0], toks, lead_tokens[i], cfg.cluster_similarity):
                target = i
                break
        if target is None:
            groups.append([c])
            lead_tokens.append(toks)
            for w in toks:
                index[w].append(len(groups) - 1)
        else:
            groups[target].append(c)

    stories = []
    for members in groups:
        lead = members[0]
        names: list[str] = []
        for m in members:
            if m.source_name not in names:
                names.append(m.source_name)
        ids = frozenset(m.source_id for m in members)
        reasons: list[str] = []
        for m in members:
            for r in m.reasons:
                if r not in reasons:
                    reasons.append(r)
        stories.append(Story(
            lead=lead,
            sources=tuple(names),
            source_ids=ids,
            score=lead.score + cfg.coverage_boost * math.log(len(ids)),
            tier=min(m.tier for m in members),
            reasons=tuple(reasons[:3]),
        ))
    return stories


_DATE_WORD = re.compile(r"^(\d+(st|nd|rd|th)?|mon|tue|wed|thu|fri|sat|sun|jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|20\d\d)$")


def _event_words(title: str) -> frozenset[str]:
    return frozenset(w for w in _tokens(title) if len(w) > 2 and w not in _TOPIC_STOP and not _DATE_WORD.match(w))


def _same_event(a: frozenset[str], b: frozenset[str], df: Counter, idf: dict) -> bool:
    shared = a & b
    if len(shared) < 3 or sum(df[w] <= 4 for w in shared) < 2:
        return False
    weight = sum(idf[w] for w in shared) / min(sum(idf[w] for w in a), sum(idf[w] for w in b))
    return weight >= (0.35 if len(shared) >= 4 else 0.5)  # three shared names alone ("Elon Musk SpaceX") need more


def merge_same_events(stories: list[Story]) -> list[Story]:
    """Second pass over stories the first clustering kept apart: two outlets covering one event in different words
    ("Tata Sons board backs listing plan" / "Tata Power shares in focus after Tata Sons board approves listing plans").
    Shared words are weighted by how rare they are today, so 'critical flaw could' or 'startup raises' never merge
    two different stories: it takes three or more shared words, two of them rare (names like 'Nuvacore' or 'Noel', in at
    most four of today's headlines), carrying a third of the shorter headline's weight (half, when only three are shared)."""
    words = [_event_words(s.lead.title) for s in stories]
    df = Counter(w for ws in words for w in ws)
    idf = {w: math.log((len(stories) + 1) / (n + 1)) for w, n in df.items()}
    order = sorted(range(len(stories)), key=lambda i: (-stories[i].score, stories[i].lead.article_id))
    kept: list[int] = []
    merged: dict[int, Story] = {}
    for i in order:
        wi = words[i]
        home = next((k for k in kept if _same_event(wi, words[k], df, idf)), None)
        if home is None:
            kept.append(i)
            continue
        base, other = merged.get(home, stories[home]), stories[i]
        merged[home] = replace(base, sources=base.sources + tuple(n for n in other.sources if n not in base.sources),
                               source_ids=base.source_ids | other.source_ids)
    return [merged.get(k, stories[k]) for k in kept]


# ---------------------------------------------------------------- selection
def topic_keys(title: str) -> set[str]:
    """Named things in a headline (Tata, Parliament, SpaceX, Reprise...). Stops one story owning a section."""
    words = {w.lower() for w in _CAP_WORD.findall(title)} - _TOPIC_STOP
    return {w[:6] for w in words}  # 6-letter stem: Parliament ~ Parliamentary


def select_digest(stories: list[Story], catalog: Catalog) -> Digest:
    cfg = catalog.digest
    eligible = merge_same_events([s for s in stories if s.score >= catalog.categories[s.lead.category].min_score])
    eligible.sort(key=lambda s: (-s.score, s.lead.article_id))

    # 1) MUST READ: exploited/critical stories claim up to must_read_urgent slots, the rest go to the
    #    best of *everything*; diversity guards apply to both
    must: list[Story] = []
    per_cat: Counter = Counter()
    per_src: Counter = Counter()

    def fill(pool: list[Story], limit: int) -> None:
        for s in pool:
            if len(must) >= limit:
                return
            if id(s) in taken or per_cat[s.lead.category] >= cfg.must_read_per_category or per_src[s.lead.source_id] >= 2:
                continue
            must.append(s)
            taken.add(id(s))
            per_cat[s.lead.category] += 1
            per_src[s.lead.source_id] += 1

    taken: set[int] = set()
    fill([s for s in eligible if s.tier == 1], min(cfg.must_read_urgent, cfg.must_read))
    fill(eligible, cfg.must_read)
    must.sort(key=lambda s: (s.tier != 1, -s.score, s.lead.article_id))

    # 2) RADAR: per-category caps, a feed can't fill more than half a category
    radar_pool: list[Story] = []
    topic_n: Counter = Counter()
    group_n: Counter = Counter()
    for m in must:  # a topic already in MUST READ counts toward its section's share
        for k in topic_keys(m.lead.title):
            topic_n[(catalog.categories[m.lead.category].group, k)] += 1
    cat_n: Counter = Counter()
    src_n: Counter = Counter()
    for s in eligible:
        if id(s) in taken:
            continue
        if len(radar_pool) >= cfg.radar_total:
            break
        cat, cap = s.lead.category, catalog.categories[s.lead.category].cap
        if cat_n[cat] >= cap or src_n[(cat, s.lead.source_id)] >= math.ceil(cap / 2):
            continue
        group = catalog.categories[cat].group
        gcap = catalog.group_caps.get(group)
        if gcap is not None and group_n[group] >= gcap:
            continue  # section budget used up
        keys, tcap = topic_keys(s.lead.title), catalog.categories[cat].topic_cap
        if tcap and any(topic_n[(group, k)] >= tcap for k in keys):
            continue  # topic already has its share of the section; stays available under "more"
        for k in keys:
            topic_n[(group, k)] += 1
        radar_pool.append(s)
        group_n[group] += 1
        cat_n[cat] += 1
        src_n[(cat, s.lead.source_id)] += 1
        taken.add(id(s))

    group_order = list(catalog.groups) + ["other"]
    radar: dict[str, list[Story]] = {}
    for g in group_order:
        items = [s for s in radar_pool if catalog.categories[s.lead.category].group == g]
        if items:
            radar[g] = sorted(items, key=lambda s: (-s.score, s.lead.article_id))

    # 3) ALSO NOTED: next best, headlines only
    rest = [s for s in eligible if id(s) not in taken]
    return Digest(must_read=must, radar=radar, also=rest[: cfg.also_noted], more=rest[:MAX_MORE])


def build_digest(
    conn: sqlite3.Connection, catalog: Catalog, now: datetime, window_hours: float, exclude_sent: bool = True,
    enrich: bool = False,
) -> Digest:
    candidates = load_candidates(conn, catalog, now, window_hours, exclude_sent=exclude_sent)
    digest = select_digest(cluster_stories(candidates, catalog), catalog)
    if enrich:  # fetch missing summaries for what will be shown, then select again with them in place
        from curated_news.ingest.enrich import enrich_summaries
        if enrich_summaries(conn, [s for s, _, _ in digest.shown()] + list(digest.more or [])):
            candidates = load_candidates(conn, catalog, now, window_hours, exclude_sent=exclude_sent)
            digest = select_digest(cluster_stories(candidates, catalog), catalog)
    digest.scanned_articles = len(candidates)
    digest.scanned_sources = len({c.source_id for c in candidates})
    return digest
