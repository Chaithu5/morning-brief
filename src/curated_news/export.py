"""Export a digest as JSON for the Mini App (static site: no backend needed)."""

import json
from datetime import datetime
from pathlib import Path

from curated_news.audio import build_segments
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
        "must_read": [_item(s, now, catalog, 320) for s in digest.must_read],
        "sections": sections,
    }
    segments = build_segments(payload)  # spoken version, 3-5 min; voiced by `curated-news audio`
    payload["script_segments"] = [[style, text] for style, text in segments]
    payload["script"] = "\n".join(text for _, text in segments)  # plain text: what the device-voice fallback reads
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
    body = json.dumps(payload, ensure_ascii=False, indent=1)
    (data / f"{payload['date']}.json").write_text(body)
    (data / "latest.json").write_text(body)
    # The files on disk are the truth: keep the newest KEEP_DAYS, drop the rest (and their voiceovers), rebuild the indexes.
    days = sorted((f.stem for f in data.glob("????-??-??.json")), reverse=True)
    for old in days[KEEP_DAYS:]:
        (data / f"{old}.json").unlink(missing_ok=True)
        (site_dir / "audio" / f"{old}.mp3").unlink(missing_ok=True)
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
