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
_ENTITY_RE = re.compile(r"&(#x?[0-9a-f]+|[a-z]{2,8});", re.I)
_BROKEN_ENTITY = re.compile(r"&#;x26;#;(\d{2,4});")  # SANS ISC sends an apostrophe as "&#;x26;#;39;"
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


# UTF-8 bytes that a feed decoded as Windows-1252 ("â€™" for "’", "â„¢" for "™"): a lead byte plus 1-3 continuation chars
_MOJIBAKE = re.compile("[\u00c2-\u00f4][\u0080-\u00bf\u0152\u0153\u0160\u0161\u0178\u017d\u017e\u0192\u02c6\u02dc\u2013\u2014\u2018-\u201e\u2020-\u2022\u2026\u2030\u2039\u203a\u20ac\u2122]{1,3}")
# what a repair may produce: Latin letters, punctuation, currency, ™/℠, Devanagari. Anything else means the text was genuine.
_PLAUSIBLE = re.compile("[\u00a0-\u024f\u0900-\u097f\u2000-\u206f\u20a0-\u20cf\u2100-\u214f]+")


def _unmangle(m: re.Match) -> str:
    try:  # bytes 0x81/0x8d/0x8f/0x90/0x9d have no cp1252 glyph and survive as the raw control character
        raw = b"".join(bytes([ord(c)]) if ord(c) < 256 else c.encode("cp1252") for c in m.group(0))
        fixed = raw.decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return m.group(0)
    return fixed if _PLAUSIBLE.fullmatch(fixed) else m.group(0)


def clean_text(raw: str | None, limit: int | None = None) -> str:
    text = html.unescape(_TAG_RE.sub(" ", raw or ""))
    if _ENTITY_RE.search(text):  # double-escaped feeds ("&amp;#xa;") leave entities behind after one pass
        text = html.unescape(text)
    text = _BROKEN_ENTITY.sub(lambda m: chr(int(m.group(1))), text)
    text = _MOJIBAKE.sub(_unmangle, text)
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
