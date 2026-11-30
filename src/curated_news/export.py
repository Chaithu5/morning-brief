"""Export a digest as JSON for the Mini App (static site: no backend needed)."""

import json
from datetime import datetime
from pathlib import Path

from curated_news.catalog import Catalog
from curated_news.compose.telegram_html import _ago, _useful_summary
from curated_news.config import ROOT
from curated_news.ranking.select import NO_TIER, Digest, Story

SITE_DIR = ROOT / "site"
MORE_PER_SECTION = 6


def _item(story: Story, now: datetime, catalog: Catalog, summary_len: int = 240) -> dict:
    group = catalog.categories[story.lead.category].group
    return {
        "group": group,
        "sub": catalog.categories[story.lead.category].sub,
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


def digest_payload(digest: Digest, catalog: Catalog, when: datetime, now: datetime) -> dict:
    sections = []
    subs = list(dict.fromkeys(c.sub for c in catalog.categories.values()))
    more_by_group: dict[str, list[Story]] = {}
    for s in digest.more or []:
        more_by_group.setdefault(catalog.categories[s.lead.category].group, []).append(s)
    for group_id, label in catalog.groups.items():
        top = sorted(digest.radar.get(group_id, []), key=lambda s: subs.index(catalog.categories[s.lead.category].sub))  # stable: score order kept inside each sub-heading
        more = [s for s in more_by_group.get(group_id, []) if all(s is not t for t in top)]
        if not top and not more:
            continue
        sections.append({
            "id": group_id,
            "label": label,
            "color": catalog.group_colors.get(group_id, "#60a5fa"),
            "items": [_item(s, now, catalog) for s in top],
            "more": [_item(s, now, catalog, 160) for s in more[:MORE_PER_SECTION]],
        })
    n_stories = len(digest.must_read) + sum(len(x["items"]) for x in sections)
    return {
        "version": 1,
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


def write_site(payload: dict, site_dir: Path | None = None) -> Path:
    site_dir = site_dir or SITE_DIR  # looked up at call time so tests can redirect it
    data = site_dir / "data"
    data.mkdir(parents=True, exist_ok=True)
    body = json.dumps(payload, ensure_ascii=False, indent=1)
    (data / f"{payload['date']}.json").write_text(body)
    (data / "latest.json").write_text(body)
    index_file = data / "index.json"
    dates = set(json.loads(index_file.read_text())) if index_file.exists() else set()
    dates.add(payload["date"])
    index_file.write_text(json.dumps(sorted(dates, reverse=True)))
    return data / f"{payload['date']}.json"
