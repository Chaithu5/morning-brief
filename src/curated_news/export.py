"""Export a digest as JSON for the Mini App (static site: no backend needed)."""

import json
import re
from datetime import datetime
from pathlib import Path

from curated_news.audio import build_section_voice, build_voice
from curated_news.catalog import Catalog
from curated_news.compose.telegram_html import _ago, _useful_summary
from curated_news.config import ROOT
from curated_news.ranking.select import NO_TIER, Digest, Story

SITE_DIR = ROOT / "site"
MORE_PER_SECTION = 6


def story_sub(story: Story, catalog: Catalog) -> str:
    """Sub-heading for a story: its category's, unless a strong signal re-files it (exploited -> Exploits & zero-days)."""
    cat = catalog.categories[story.lead.category]
    if not cat.sub:
        return ""
    # a signal may only re-file into a sub-tab of the SAME tab (a ransomware story in Tech must not invent a Ransomware chip there)
    own = {c.sub for c in catalog.categories.values() if c.group == cat.group and c.sub}
    by_label = {s.label: s.sub for s in catalog.signals if s.sub and (s.sub in own or cat.group in s.sub_groups)}
    return next((by_label[label] for label in story.reasons if label in by_label), cat.sub)  # reasons: strongest first


def _item(story: Story, now: datetime, catalog: Catalog, summary_len: int = 240) -> dict:
    group = catalog.categories[story.lead.category].group
    return {
        "group": group,
        "sub": story_sub(story, catalog),
        "n_sources": len(story.sources),
        "title": story.lead.title,
        "url": story.lead.url,
        "source": story.sources[0],
        "also": list(story.sources[1:4]),
        "age": _ago(story, now),
        "tier": 0 if story.tier == NO_TIER else story.tier,
        "chips": list(story.reasons[:2]),
        "summary": _useful_summary(story, summary_len),
    }


_KEV_TITLE = re.compile(r"^Actively exploited: (.+?) \(CVE-[\d-]+\)$")
_WHY = (  # first matching signal wins; a second phrasing covers a repeat; written for a security engineer in India, never filler
    ("Exploited", ("Attackers are using this right now. {check} it is a patch-first item, ahead of anything merely critical.",
                   "Another flaw already under attack. {check} move it to the top of the patch queue.")),
    ("Critical", ("Not known to be exploited yet, but flaws this severe usually are within days. Check your exposure before then.",
                  "Severe enough that exploits tend to follow quickly. Worth confirming whether it touches anything you run.")),
    ("Supply chain", ("Poisoned packages reach you through the build pipeline, not the perimeter. Worth a look at your lockfiles.",
                      "Another reminder that dependencies are attack surface. Pinning and review catch most of this.")),
    ("AI attack", ("Attacks on AI assistants and agents are moving from research papers to real use. Expect it in tools you approve.",
                   "AI tools are a new way in. The same checks you apply to plugins and integrations apply here.")),
    ("Ransomware", ("Shows who the active gangs are hitting this week. Check whether a vendor or partner of yours is on the list.",
                    "How this gang gets in matters more than who it hit: the same tricks work everywhere.")),
    ("Breach", ("Stolen data fuels the next round of phishing and password stuffing. Check whether your people or vendors are in it.",
                "Another breach to learn from: how they got in is the part worth reading.")),
    ("Patch day", ("Another batch for the patch queue. Start with anything internet-facing.",)),
    ("Regulatory", ("A rule Indian regulated firms will have to act on. Compliance and security teams usually share the work.",)),
    ("Escalation", ("Escalation here moves oil, shipping and markets, and usually brings state-backed hacking with it.",)),
    ("Frontier AI", ("A shift at the frontier of AI that will show up in the tools your company uses.",)),
    ("Funding", ("Shows where startup money is flowing in India right now.",)),
)
_WHY_INDIA_RANSOMWARE = "Ransomware is hitting Indian organisations. Check whether any of them are your vendors, customers or group companies."
_WHY_BY_CATEGORY = {
    "markets_in": "Sets the tone for Dalal Street today.",
    "ipo_in": "A listing worth knowing about before the market opens.",
    "markets_us": "What happened overnight usually decides how Indian markets open.",
    "economy": "Energy and rates move prices and markets in India too.",
}


def why_it_matters(story: Story, used: set[str] | None = None) -> str:
    """One Axios-style line on why a must-read matters to the reader. Never repeats a line already in `used`;
    empty when there's nothing honest left to say."""
    used = used if used is not None else set()
    m = _KEV_TITLE.match(story.lead.title)
    check = f"If you run {m.group(1)}," if m else "If you run the affected product,"
    options = []
    if "Ransomware" in story.reasons and "India" in story.reasons:
        options.append(_WHY_INDIA_RANSOMWARE)
    for label, lines in _WHY:
        if label in story.reasons:
            options += [line.format(check=check) for line in lines]
            break
    if "India" in story.reasons and story.lead.category in ("cyber", "india_cyber", "cve", "vendor_patch"):
        options.append("Directly affects Indian organisations, and often the agencies that oversee them.")
    options.append(_WHY_BY_CATEGORY.get(story.lead.category, ""))
    line = next((o for o in options if o and o not in used), "")
    used.add(line)
    return line


def threat_level(digest: Digest) -> dict:
    """One honest line for the top of the page, counted from what the briefing actually shows."""
    seen, exploited, critical, ransom = set(), 0, 0, 0
    for s, section, _ in digest.shown():
        if section == "also" or s.lead.url in seen:  # only what the page lists, so the count matches the urgent sheet
            continue
        seen.add(s.lead.url)
        if "Exploited" in s.reasons:
            exploited += 1
        elif s.tier == 1:
            critical += 1
        if "Ransomware" in s.reasons:
            ransom += 1
    plural = lambda n, word: f"{n} {word}" + ("" if n == 1 else "s")
    parts = [p for n, p in (
        (exploited, plural(exploited, "actively exploited flaw")),
        (critical, plural(critical, "critical bug")),
        (ransom, plural(ransom, "ransomware claim")),
    ) if n][:2]  # a glance, not a report
    level = "Severe" if exploited >= 3 else "Elevated" if exploited or critical >= 2 else "Guarded"
    text = ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1] if parts else "No exploited or critical flaws in today\u2019s news"
    return {"level": level, "text": text, "exploited": exploited, "critical": critical}


def _sub_rank(sub: str, catalog: Catalog) -> int:
    return catalog.sub_order.index(sub) if sub in catalog.sub_order else len(catalog.sub_order)


def _spread(more: list[Story], catalog: Catalog) -> list[Story]:
    """Extras for a section: top few overall, or a few per sub-heading so every sub-tab has something beyond the briefing."""
    if not any(story_sub(s, catalog) for s in more):
        return more[:MORE_PER_SECTION]
    taken: dict[str, int] = {}
    out = []
    for s in more:  # already ordered by sub-heading, then score
        sub = story_sub(s, catalog)
        if taken.get(sub, 0) < 3:
            taken[sub] = taken.get(sub, 0) + 1
            out.append(s)
    return out


def digest_payload(digest: Digest, catalog: Catalog, when: datetime, now: datetime, owner: str = "") -> dict:
    sections = []
    more_by_group: dict[str, list[Story]] = {}
    for s in digest.more or []:
        more_by_group.setdefault(catalog.categories[s.lead.category].group, []).append(s)
    for group_id, label in catalog.groups.items():
        top = sorted(digest.radar.get(group_id, []), key=lambda s: _sub_rank(story_sub(s, catalog), catalog))  # stable: score order kept inside each sub-heading
        more = sorted((s for s in more_by_group.get(group_id, []) if all(s is not t for t in top)), key=lambda s: _sub_rank(story_sub(s, catalog), catalog))
        if not top and not more:
            continue
        items = [_item(s, now, catalog) for s in top]
        extras = [_item(s, now, catalog, 160) for s in _spread(more, catalog)]
        present = {i["sub"] for i in items + extras if i["sub"]}
        sections.append({
            "id": group_id,
            "label": label,
            "color": catalog.group_colors.get(group_id, "#60a5fa"),
            "subs": sorted(present, key=lambda x: _sub_rank(x, catalog)),  # drives the clickable sub-tabs
            "items": items,
            "more": extras,
        })
    n_stories = len(digest.must_read) + sum(len(x["items"]) for x in sections)
    used: set[str] = set()
    payload = {
        "version": 1,
        "owner": owner,
        "date": when.date().isoformat(),
        "label": when.strftime("%A, %d %B %Y"),
        "generated": when.strftime("%H:%M IST"),
        "stats": {
            "scanned": digest.scanned_articles,
            "sources": digest.scanned_sources,
            "must_read": len(digest.must_read),
            "stories": n_stories,
            "minutes": max(round(n_stories * 0.5), 1),  # ~30 s per story
        },
        "threat": threat_level(digest),
        "must_read": [{**_item(s, now, catalog, 320), "why": why_it_matters(s, used)} for s in digest.must_read],
        "sections": sections,
    }
    segments = build_voice(payload)  # spoken version, 3-5 min; voiced by `curated-news audio`
    payload["script_segments"] = [[style, text] for style, text, _ in segments]
    payload["script_urls"] = [url for _, _, url in segments]  # which story each line is about: the page follows along
    payload["script"] = "\n".join(text for _, text, _ in segments)  # plain text: what the device-voice fallback reads
    payload["section_voice"] = {  # each section read out on its own, as [style, text, story url] lines
        s["id"]: [list(line) for line in build_section_voice(s)] for s in sections if s.get("items")
    }
    return payload


KEEP_DAYS = 15  # how many past briefings stay readable in the app


def _archive_entry(day: dict) -> dict:
    must = day.get("must_read", [])
    st = day.get("stats", {})
    return {
        "date": day["date"],
        "label": day.get("label", day["date"]),
        "stories": st.get("stories", 0),
        "minutes": st.get("minutes", 0),
        "must": st.get("must_read", len(must)),
        "top": [{"title": m["title"], "source": m.get("source", "")} for m in must[:3]],
    }


def write_site(payload: dict, site_dir: Path | None = None) -> Path:
    site_dir = site_dir or SITE_DIR  # looked up at call time so tests can redirect it
    data = site_dir / "data"
    data.mkdir(parents=True, exist_ok=True)

    date_str = payload['date']
    if not re.match(r'^\d{4}-\d{2}-\d{2}$', date_str):
        raise ValueError(f"Invalid date format: {date_str} (expected YYYY-MM-DD)")

    body = json.dumps(payload, ensure_ascii=False, indent=1)
    (data / f"{date_str}.json").write_text(body)
    (data / "latest.json").write_text(body)
    # The files on disk are the truth: keep the newest KEEP_DAYS, drop the rest (and their voiceovers), rebuild the indexes.
    days = sorted((f.stem for f in data.glob("????-??-??.json")), reverse=True)
    for old in days[KEEP_DAYS:]:
        (data / f"{old}.json").unlink(missing_ok=True)
        for mp3 in (site_dir / "audio").glob(f"{old}*.mp3"):  # the briefing and its section read-outs
            mp3.unlink(missing_ok=True)
    days = days[:KEEP_DAYS]
    (data / "index.json").write_text(json.dumps(days))
    entries = []
    for d in days:
        try:
            entries.append(_archive_entry(json.loads((data / f"{d}.json").read_text())))
        except (ValueError, KeyError):
            continue  # a damaged day never breaks the archive
    (data / "archive.json").write_text(json.dumps(entries, ensure_ascii=False))
    return data / f"{payload['date']}.json"
