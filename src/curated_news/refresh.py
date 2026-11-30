"""Refresh (every 4 hours after the briefing): add the most important stories published since the morning briefing, without changing what was sent.

The day's page keeps the morning briefing exactly as it was and gains a "Since this morning" block on top. Added stories are
recorded against the day's digest, so tomorrow's briefing does not offer them again, and the day's archive stays the one
record of what was shown that day. Sends nothing to Telegram.
"""

import json
import math
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from curated_news import export
from curated_news.audio import build_section_voice
from curated_news.catalog import Catalog
from curated_news.ranking.select import (
    _event_words, _jaccard, _same_event, _tokens, cluster_stories, load_candidates, merge_same_events, select_digest,
)

IST = ZoneInfo("Asia/Kolkata")
PER_REFRESH = 6       # new stories added by one refresh at most
KEEP = 20             # the block never grows past this; the oldest additions drop off the page (they stay in the ledger)
PER_CATEGORY = 2
REFRESH_BAR = 1.25    # a refresh addition clears its category's bar by a quarter and scores at least
REFRESH_FLOOR = 6.5   # this much, unless it carries an urgent or important signal
SINCE_ID = "since"


def _shown(payload: dict) -> list[dict]:
    items = list(payload.get("must_read", []))
    for sec in payload.get("sections", []):
        items += sec.get("items", []) + sec.get("more", [])
    return items + list((payload.get("since") or {}).get("items", []))


def carry_since(payload: dict, previous: dict | None) -> dict:
    """Keep an earlier refresh's additions when the day's page is rebuilt (a redeploy), without showing them twice."""
    since = (previous or {}).get("since")
    if not since or previous.get("date") != payload.get("date"):
        return payload
    urls = {i["url"] for i in since.get("items", [])}
    payload["must_read"] = [i for i in payload.get("must_read", []) if i["url"] not in urls]
    for sec in payload.get("sections", []):
        sec["items"] = [i for i in sec.get("items", []) if i["url"] not in urls]
        sec["more"] = [i for i in sec.get("more", []) if i["url"] not in urls]
    payload["since"] = since
    payload["updated"] = previous.get("updated", payload.get("generated"))
    payload.setdefault("section_voice", {})[SINCE_ID] = (previous.get("section_voice") or {}).get(SINCE_ID, [])
    return payload


def refresh_site(conn: sqlite3.Connection, catalog: Catalog, now: datetime, window_hours: float,
                 site_dir: Path | None = None) -> list[str] | None:
    """Add today's best new stories to today's page. Returns their headlines, or None when there is no sent briefing to add to."""
    when = now.astimezone(IST)
    date = when.date().isoformat()
    row = conn.execute("SELECT id, created_at FROM digests WHERE digest_date = ? AND status = 'sent'", (date,)).fetchone()
    site_dir = site_dir or export.SITE_DIR
    path = site_dir / "data" / f"{date}.json"
    if not row or not path.exists():
        return None
    payload = json.loads(path.read_text())
    morning = datetime.fromisoformat(row["created_at"])

    stories = cluster_stories(load_candidates(conn, catalog, now, window_hours), catalog)  # sent articles excluded
    eligible = merge_same_events([s for s in stories if s.score >= catalog.categories[s.lead.category].min_score])
    shown = _shown(payload)
    shown_urls = {i["url"] for i in shown}
    shown_words = [_event_words(i["title"]) for i in shown]
    shown_tokens = [_tokens(i["title"]) for i in shown]
    words = [_event_words(s.lead.title) for s in eligible]
    df = Counter(w for ws in words + shown_words for w in ws)
    idf = {w: math.log((len(words) + len(shown_words) + 1) / (n + 1)) for w, n in df.items()}

    def already_covered(i: int) -> bool:
        s = eligible[i]
        toks = _tokens(s.lead.title)
        return (s.lead.url in shown_urls
                or any(_jaccard(toks, t) >= catalog.digest.cluster_similarity for t in shown_tokens)
                or any(_same_event(words[i], w, df, idf) for w in shown_words))

    def worth_adding(s) -> bool:
        return s.tier <= 2 or s.score >= max(REFRESH_BAR * catalog.categories[s.lead.category].min_score, REFRESH_FLOOR)

    fresh = [eligible[i] for i in range(len(eligible))
             if eligible[i].lead.published_at >= morning and worth_adding(eligible[i]) and not already_covered(i)]
    # the morning's own judgement, applied to what is new: its must-reads first, then the rest of its picks by score
    pick = select_digest(fresh, catalog)
    ranked = pick.must_read + sorted((s for v in pick.radar.values() for s in v), key=lambda s: (-s.score, s.lead.article_id))
    picked, per_cat = [], Counter()
    for s in ranked:
        if len(picked) >= PER_REFRESH:
            break
        if per_cat[s.lead.category] >= PER_CATEGORY:
            continue
        picked.append(s)
        per_cat[s.lead.category] += 1

    stamp = when.strftime("%H:%M IST")
    if picked:
        since = payload.get("since") or {"items": []}
        since["items"] = ([dict(export._item(s, now, catalog), added=when.strftime("%H:%M")) for s in picked] + since["items"])[:KEEP]
        payload["since"] = since
        payload.setdefault("section_voice", {})[SINCE_ID] = [
            list(line) for line in build_section_voice({"id": SINCE_ID, "label": "Since this morning", "items": since["items"]})
        ]
        base = conn.execute("SELECT COALESCE(MAX(rank), 0) FROM digest_items WHERE digest_id = ?", (row["id"],)).fetchone()[0]
        for k, s in enumerate(picked, 1):
            conn.execute(
                "INSERT OR IGNORE INTO digest_items (digest_id, article_id, section, category, rank) VALUES (?,?,?,?,?)",
                (row["id"], s.lead.article_id, SINCE_ID, s.lead.category, base + k),
            )
        conn.commit()
    payload["updated"] = stamp  # also when nothing new cleared the bar: the page then says it is current as of now
    export.write_site(payload, site_dir)
    return [s.lead.title for s in picked]
