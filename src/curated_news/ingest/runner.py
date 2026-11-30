"""Fetch all enabled feeds. One bad feed never fails the run."""

import logging
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from urllib.parse import urlsplit

import feedparser
import httpx

from curated_news.catalog import Catalog, Source
from curated_news.ingest.normalize import Article, normalize_entry

log = logging.getLogger("curated_news.ingest")

USER_AGENT = "Mozilla/5.0 (compatible; CuratedNewsBot/0.1; personal feed reader)"
BROWSER_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36 curated-news/0.1"
TIMEOUT = httpx.Timeout(15.0, connect=8.0)
MAX_WORKERS = 8
MAX_ENTRIES_PER_FEED = 100  # newest-first; protects the DB from firehose feeds


def _matches_any(text: str, terms: list[str]) -> bool:
    low = text.lower()
    return any(re.search(rf"\b{re.escape(t.lower())}\b", low) for t in terms)


@dataclass
class FeedResult:
    source: Source
    articles: list[Article] = field(default_factory=list)
    error: str | None = None


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def sync_sources(conn: sqlite3.Connection, catalog: Catalog) -> None:
    """Make the DB sources table mirror sources.yaml (keeps health columns)."""
    for s in catalog.sources:
        conn.execute(
            """INSERT INTO sources (id, name, url, category, weight, enabled)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 name=excluded.name, url=excluded.url, category=excluded.category,
                 weight=excluded.weight, enabled=excluded.enabled""",
            (s.id, s.name, s.url, s.category, s.weight, int(s.enabled)),
        )
    ids = [s.id for s in catalog.sources]
    marks = ",".join("?" * len(ids))
    conn.execute(f"UPDATE sources SET enabled=0 WHERE id NOT IN ({marks})", ids)
    conn.commit()


def fetch_source(
    source: Source, client: httpx.Client, now: datetime, trusted: tuple[str, ...] = ()
) -> FeedResult:
    result = FeedResult(source)
    try:
        resp = client.get(source.url, headers={"User-Agent": BROWSER_UA} if source.browser_ua else None)
        resp.raise_for_status()
        parsed = feedparser.parse(resp.content)
        if parsed.bozo and not parsed.entries:
            raise ValueError(f"unparseable feed: {type(parsed.bozo_exception).__name__}")
        from_google_news = "news.google.com" in source.url
        for entry in parsed.entries[:MAX_ENTRIES_PER_FEED]:
            article = normalize_entry(entry, now)
            if not article:
                continue
            if from_google_news and " - " in article.title:  # split "Title - Publisher"
                title, publisher = article.title.rsplit(" - ", 1)
                article = replace(article, title=title, publisher=publisher.strip())
            if source.block_domains:
                host = urlsplit(article.url).netloc.lower()
                if any(host == d or host.endswith("." + d) for d in source.block_domains):
                    continue
            if source.trusted_only and from_google_news:
                publisher = (article.publisher or "").lower()
                if not any(t in publisher for t in trusted):
                    continue  # aggregator result from an outlet we don't vouch for
            if source.must_match and not _matches_any(f"{article.title} {article.summary}", source.must_match):
                continue
            result.articles.append(article)
        if not result.articles and not source.must_match:
            raise ValueError("feed parsed but contained no usable entries")
    except Exception as exc:  # isolation boundary: record, never propagate
        result.error = f"{type(exc).__name__}: {exc}"[:300]
    return result


def run_ingest(conn: sqlite3.Connection, catalog: Catalog) -> list[FeedResult]:
    sync_sources(conn, catalog)
    sources = [s for s in catalog.sources if s.enabled]
    trusted = tuple(t.lower() for t in catalog.trusted_publishers)
    now = datetime.now(timezone.utc)
    headers = {"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"}
    with httpx.Client(timeout=TIMEOUT, headers=headers, follow_redirects=True) as client:
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            results = list(pool.map(lambda s: fetch_source(s, client, now, trusted), sources))

    for r in results:  # DB writes stay on the main thread
        if r.error:
            conn.execute(
                "UPDATE sources SET last_error=?, consecutive_failures=consecutive_failures+1 WHERE id=?",
                (r.error, r.source.id),
            )
            log.warning("feed failed source=%s error=%s", r.source.id, r.error)
            continue
        new = 0
        for a in r.articles:
            cur = conn.execute(
                """INSERT OR IGNORE INTO articles
                   (source_id, url, url_hash, title, summary, published_at, fetched_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (r.source.id, a.url, a.url_hash, a.title, a.summary, _iso(a.published_at), _iso(now)),
            )
            new += cur.rowcount
        conn.execute(
            "UPDATE sources SET last_success_at=?, last_error=NULL, consecutive_failures=0 WHERE id=?",
            (_iso(now), r.source.id),
        )
        log.info("feed ok source=%s entries=%d new=%d", r.source.id, len(r.articles), new)
    conn.commit()
    return results
