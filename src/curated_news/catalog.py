"""Loads and validates config/sources.yaml (config as data)."""

import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

from curated_news.config import SOURCES_FILE


class Category(BaseModel):
    label: str
    weight: float
    cap: int = Field(gt=0)               # max radar items from this category
    emoji: str = "\u25aa\ufe0f"
    group: str = "other"                 # which radar block it renders under
    min_score: float = 3.0               # quality bar: below this, never shown
    sub: str = ""                         # sub-heading inside its section (e.g. Threats / Vulnerabilities)
    topic_cap: int = 0                   # max top-list stories sharing a named topic (0 = off)
    window_hours: float | None = None    # overrides global lookback (slow publishers)
    half_life_hours: float = 18.0        # freshness decay speed


class Signal(BaseModel):
    """A named reason an item deserves attention (drives score + the 'why' chip)."""

    label: str
    emoji: str = ""
    tier: int = Field(default=3, ge=0, le=3)  # 1 = red, 2 = orange, 3 = yellow, 0 = noise
    boost: float
    terms: list[str]
    only_in: list[str] = []              # restrict to these categories (empty = everywhere)
    title_only: bool = False              # match the headline only; summaries mention these words in passing
    sub: str = ""                         # re-files a story under this sub-tab...
    sub_groups: list[str] = []            # ...but only for stories in these tabs (or when the tab already owns that sub-tab)


class DigestConfig(BaseModel):
    must_read: int = 5
    must_read_per_category: int = 2
    must_read_urgent: int = 3            # slots exploited/critical stories get first; the rest stay open to everything
    radar_total: int = 16
    also_noted: int = 8
    cluster_similarity: float = 0.55
    coverage_boost: float = 2.0          # points * ln(distinct sources)


class Source(BaseModel):
    id: str
    name: str
    url: str
    category: str
    weight: float = 1.0
    enabled: bool = True
    must_match: list[str] = []      # keep only entries mentioning one of these terms
    exclude: list[str] = []         # ...and never entries whose title mentions one of these
    title_rewrite: list[str] = []   # [regex, replacement]: reword a feed's machine-made titles
    block_domains: list[str] = []   # drop links to these sites (e.g. Reddit via an aggregator feed)
    trusted_only: bool = False      # Google News queries: keep only publishers on `trusted_publishers`
    browser_ua: bool = False        # some sites 403 the bot UA, others 403 browser UAs; opt in per source
    format: Literal["feed", "cisa_kev"] = "feed"   # cisa_kev: CISA's Known Exploited Vulnerabilities JSON catalog


class Catalog(BaseModel):
    groups: dict[str, str] = {}
    sub_order: list[str] = []           # display order of sub-headings inside a section
    group_caps: dict[str, int] = {}     # max top-list stories per section: keeps the whole briefing ~20 min
    trusted_publishers: list[str] = []  # allowlist for aggregator (Google News) results
    group_colors: dict[str, str] = {}  # section accent colour (hex) for the image + Mini App
    categories: dict[str, Category]
    signals: list[Signal] = []
    digest: DigestConfig = DigestConfig()
    sources: list[Source]

    @model_validator(mode="after")
    def _check_refs(self) -> "Catalog":
        ids = [s.id for s in self.sources]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise ValueError(f"duplicate source ids: {sorted(dupes)}")
        unknown = {s.category for s in self.sources} - set(self.categories)
        if unknown:
            raise ValueError(f"sources reference unknown categories: {sorted(unknown)}")
        bad_groups = {c.group for c in self.categories.values()} - set(self.groups) - {"other"}
        if bad_groups:
            raise ValueError(f"categories reference unknown groups: {sorted(bad_groups)}")
        if set(self.group_colors) - set(self.groups):
            raise ValueError(f"group_colors reference unknown groups: {sorted(set(self.group_colors) - set(self.groups))}")
        bad_scope = {c for s in self.signals for c in s.only_in} - set(self.categories)
        if bad_scope:
            raise ValueError(f"signals reference unknown categories: {sorted(bad_scope)}")
        for s in self.sources:
            if s.title_rewrite:
                if len(s.title_rewrite) != 2:
                    raise ValueError(f"{s.id}: title_rewrite is [regex, replacement]")
                re.compile(s.title_rewrite[0])
        return self


def load_catalog(path: Path = SOURCES_FILE) -> Catalog:
    return Catalog.model_validate(yaml.safe_load(path.read_text()))
