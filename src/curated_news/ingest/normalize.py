"""Turn raw feedparser entries into clean, comparable article records."""

import hashlib
import html
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_PARAMS = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "ref_src", "guccounter"}
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_LEAD_JUNK = re.compile(r"^[^\w\"'\[(\u2018\u201c]+")
SUMMARY_MAX = 500


@dataclass(frozen=True)
class Article:
    url: str
    url_hash: str
    title: str
    summary: str
    published_at: datetime  # tz-aware UTC
    publisher: str = ""     # aggregator results only (Google News): the outlet behind the link


def canonical_url(url: str) -> str:
    """Strip tracking params + fragment so the same story hashes identically."""
    parts = urlsplit(url.strip())
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    ]
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, urlencode(query), ""))


def url_hash(url: str) -> str:
    return hashlib.sha256(canonical_url(url).encode()).hexdigest()


def clean_text(raw: str | None, limit: int | None = None) -> str:
    text = html.unescape(_TAG_RE.sub(" ", raw or ""))
    text = _WS_RE.sub(" ", text).strip()
    if limit and len(text) > limit:
        text = text[: limit - 1].rstrip() + "\u2026"
    return text


def _entry_datetime(entry, now: datetime) -> datetime:
    for key in ("published_parsed", "updated_parsed"):
        parsed = entry.get(key)
        if parsed:
            try:
                dt = datetime(*parsed[:6], tzinfo=timezone.utc)
            except (TypeError, ValueError):
                continue
            return min(dt, now)  # clamp bad future dates
    return now


def normalize_entry(entry, now: datetime) -> Article | None:
    """Return None for entries missing a usable link or title."""
    link = (entry.get("link") or "").strip()
    title = _LEAD_JUNK.sub("", clean_text(entry.get("title")))
    if not link.startswith(("http://", "https://")) or not title:
        return None
    summary = clean_text(entry.get("summary") or entry.get("description"), SUMMARY_MAX)
    return Article(
        url=canonical_url(link),
        url_hash=url_hash(link),
        title=title,
        summary=summary,
        published_at=_entry_datetime(entry, now),
    )
