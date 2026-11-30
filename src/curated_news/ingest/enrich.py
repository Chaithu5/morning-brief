"""Best-effort summaries for the few stories that are shown without one.

Google News items arrive headline-only, and some feeds omit descriptions. For those (and only those, ~10 a day) we open
the real article and read its og:description. Every step is optional: publishers that block bots simply stay blank.
"""

import html
import json
import logging
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import httpx

from curated_news.ingest.normalize import clean_text

log = logging.getLogger(__name__)

BROWSER = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
MIN_USEFUL = 60          # shorter than this counts as "no summary"
MAX_LOOKUPS = 24
_META = re.compile(r'<meta[^>]+(?:property=["\']og:description["\']|name=["\']description["\'])[^>]*>', re.I)
_CONTENT = re.compile(r'content=["\']([^"\']+)["\']', re.I)


def _resolve_google_news(client: httpx.Client, url: str) -> str | None:
    """Google News links are wrappers; ask Google for the publisher URL (needs the page's signature + timestamp)."""
    gid = url.split("/articles/")[-1].split("?")[0]
    page = client.get(f"https://news.google.com/rss/articles/{gid}").text
    sig = re.search(r'data-n-a-sg="([^"]+)"', page)
    ts = re.search(r'data-n-a-ts="([^"]+)"', page)
    if not (sig and ts):
        return None
    inner = (f'["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,null,null,null,0,1],'
             f'"X","X",1,[1,1,1],1,1,null,0,0,null,0],"{gid}",{ts.group(1)},"{sig.group(1)}"]')
    body = "f.req=" + quote(json.dumps([[["Fbv4je", inner, None, "generic"]]]))
    resp = client.post("https://news.google.com/_/DotsSplashUi/data/batchexecute", content=body,
                       headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"})
    found = re.search(r'garturlres\\",\\"(.*?)\\"', resp.text)
    return found.group(1) if found else None


_WORD = re.compile(r"[a-z0-9]{5,}")
_COMMON = {"about", "after", "their", "there", "these", "which", "would", "could", "under", "where", "while", "other", "first", "years"}


def _about_the_story(text: str, title: str) -> bool:
    """A site-wide description ("SEBI is made for protecting investors...") shares no real word with the headline."""
    words = set(_WORD.findall(title.lower())) - _COMMON
    return not words or bool(words & set(_WORD.findall(text.lower())))


def _description(client: httpx.Client, url: str) -> str:
    if "news.google.com" in url:
        url = _resolve_google_news(client, url) or ""
        if not url:
            return ""
    resp = client.get(url)
    if resp.status_code != 200:
        return ""
    for tag in _META.findall(resp.text[:200_000]):
        content = _CONTENT.search(tag)
        if content:
            text = clean_text(html.unescape(content.group(1)), 300)
            if len(text) >= MIN_USEFUL:
                return text
    return ""


def _lookup(url: str, title: str = "") -> str:
    if "news.google.com" in url:
        time.sleep(0.8)  # Google rate-limits bursts (HTTP 429); the lookups are few, so go gently
    try:
        with httpx.Client(headers=BROWSER, timeout=8.0, follow_redirects=True) as client:
            text = _description(client, url)
    except Exception:  # blocked, timed out, odd markup: leave the summary blank
        return ""
    return text if _about_the_story(text, title) else ""


def enrich_summaries(conn: sqlite3.Connection, stories) -> int:
    """Fill in missing summaries for the given stories (stored on the lead article). Returns how many were found."""
    from curated_news.compose.telegram_html import _useful_summary  # "missing" = nothing beyond the headline
    wanted = {s.lead.article_id: (s.lead.url, s.lead.title) for s in stories if not _useful_summary(s, 300)}
    wanted = dict(list(wanted.items())[:MAX_LOOKUPS])
    if not wanted:
        return 0
    with ThreadPoolExecutor(max_workers=3) as pool:
        found = list(zip(wanted, pool.map(lambda ut: _lookup(*ut), wanted.values())))
    filled = 0
    for article_id, text in found:
        if text:
            conn.execute("UPDATE articles SET summary = ? WHERE id = ?", (text, article_id))
            filled += 1
    conn.commit()
    log.info("summaries added: %d of %d requested", filled, len(wanted))
    return filled
