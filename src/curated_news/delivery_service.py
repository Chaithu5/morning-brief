"""Build -> persist -> send a digest with an exactly-once guarantee per IST date."""

import json
import logging
import sqlite3
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from curated_news.catalog import Catalog
from curated_news.compose.telegram_html import compose_digest
from curated_news.deliver.telegram import TelegramClient
from curated_news.export import digest_payload, write_site
from curated_news.ranking.select import Digest, build_digest

IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger("curated_news.delivery")
OUTBOX_FILE, CARD_FILE = "outbox.json", "card.png"


@dataclass
class SendResult:
    status: str            # sent | already_sent
    messages: int = 0
    digest_date: str = ""


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def render(digest: Digest, catalog: Catalog, now: datetime, app_hint: bool = False) -> list[str]:
    return compose_digest(digest, catalog, now.astimezone(IST), now, app_hint=app_hint)


def _delete_digest(conn: sqlite3.Connection, digest_id: int) -> None:
    for table in ("deliveries", "digest_items"):
        conn.execute(f"DELETE FROM {table} WHERE digest_id = ?", (digest_id,))
    conn.execute("DELETE FROM digests WHERE id = ?", (digest_id,))


def prepare_digest(
    conn: sqlite3.Connection,
    catalog: Catalog,
    now: datetime,
    window_hours: float,
    outbox: Path,
    force: bool = False,
    with_card: bool = True,
    webapp_url: str = "",
    owner: str = "",
    enrich: bool = False,
) -> SendResult:
    """Build today's digest, record it, write the site data, and leave what to send in `outbox`. Sends nothing."""
    date = now.astimezone(IST).date().isoformat()
    row = conn.execute("SELECT id, status FROM digests WHERE digest_date = ?", (date,)).fetchone()
    if row and row["status"] == "sent" and not force:
        return SendResult("already_sent", digest_date=date)
    if row:  # failed/building leftovers, or --force: rebuild from scratch
        _delete_digest(conn, row["id"])
        conn.commit()

    digest = build_digest(conn, catalog, now, window_hours, enrich=enrich)
    messages = render(digest, catalog, now, app_hint=bool(webapp_url))
    try:  # the Mini App is an enhancement: an export problem must never block the chat briefing
        write_site(digest_payload(digest, catalog, now.astimezone(IST), now, owner))
    except Exception as exc:
        log.warning("site export skipped: %s", type(exc).__name__)
    cur = conn.execute(
        "INSERT INTO digests (digest_date, status, message_body, created_at) VALUES (?, 'building', ?, ?)",
        (date, "\n<!--split-->\n".join(messages), _iso(now)),
    )
    digest_id = cur.lastrowid
    for story, section, rank in digest.shown():
        conn.execute(
            "INSERT OR IGNORE INTO digest_items (digest_id, article_id, section, category, rank) VALUES (?,?,?,?,?)",
            (digest_id, story.lead.article_id, section, story.lead.category, rank),
        )
    conn.commit()

    card_png = None
    if with_card and digest.must_read:
        try:
            from curated_news.compose.card import render_card
            card_png = render_card(digest, now.astimezone(IST), catalog, owner)
        except Exception as exc:  # image is optional; fall back to text, never block the briefing
            log.warning("briefing image skipped: %s", type(exc).__name__)
    n_stories = len(digest.must_read) + sum(len(v) for v in digest.radar.values())
    who = f"{owner}, your news for today" if owner else "Your news for today"
    outbox.mkdir(parents=True, exist_ok=True)
    (outbox / CARD_FILE).unlink(missing_ok=True)
    if card_png:
        (outbox / CARD_FILE).write_bytes(card_png)
    (outbox / OUTBOX_FILE).write_text(json.dumps({
        "date": date,
        "messages": messages,
        "caption": f"<b>{who}</b>\n{now.astimezone(IST).strftime('%A, %d %B')} \u00b7 {n_stories} stories \u00b7 about {max(round(n_stories * 0.5), 1)} min",
        "must_read": len(digest.must_read),
    }))
    return SendResult("prepared", digest_date=date)


def deliver_digest(conn: sqlite3.Connection, client: TelegramClient, chat_id: str, outbox: Path, webapp_url: str = "") -> SendResult:
    """Send what prepare_digest left in `outbox`, exactly once per IST date."""
    box = json.loads((outbox / OUTBOX_FILE).read_text())
    date = box["date"]
    row = conn.execute("SELECT id, status FROM digests WHERE digest_date = ?", (date,)).fetchone()
    if not row:
        raise RuntimeError(f"no prepared digest for {date}")
    if row["status"] == "sent":
        return SendResult("already_sent", digest_date=date)
    digest_id = row["id"]
    card_path = outbox / CARD_FILE
    card_png = card_path.read_bytes() if card_path.exists() else None
    messages = box["messages"]

    first_id = None
    sent_count = 0
    # ?v=<date> makes Telegram's in-app browser fetch the current page instead of a cached older version
    app_url = f"{webapp_url.rstrip('/')}/?v={date}" if webapp_url else ""
    button = {"inline_keyboard": [[{"text": "Open today's briefing", "web_app": {"url": app_url}}]]} if webapp_url else None
    try:
        if card_png and webapp_url:
            # image-only mode: one glanceable picture + the button. The detail lives in the Mini App.
            result = client.send_photo(chat_id, card_png, box["caption"], reply_markup=button)
            first_id, sent_count, messages = result["message_id"], 1, []
        elif card_png:
            client.send_photo(chat_id, card_png, f"<b>Daily briefing</b> \u00b7 {box['must_read']} must-read")
        for i, msg in enumerate(messages):
            if i:
                time.sleep(1.0)  # stay well inside Telegram's per-chat rate limit
            result = client.send_message(chat_id, msg, reply_markup=button if i == 0 else None)
            first_id = first_id or result["message_id"]
            sent_count += 1
    except Exception:
        conn.execute("UPDATE digests SET status = 'failed' WHERE id = ?", (digest_id,))
        conn.execute(
            "INSERT INTO deliveries (digest_id, channel, external_id, status, sent_at) VALUES (?, 'telegram', ?, 'failed', ?)",
            (digest_id, str(first_id) if first_id else None, _iso(datetime.now(timezone.utc))),
        )
        conn.commit()  # items of a non-'sent' digest are not excluded, so a retry re-offers them
        raise

    conn.execute(
        "INSERT INTO deliveries (digest_id, channel, external_id, status, sent_at) VALUES (?, 'telegram', ?, 'sent', ?)",
        (digest_id, str(first_id), _iso(datetime.now(timezone.utc))),
    )
    conn.execute("UPDATE digests SET status = 'sent' WHERE id = ?", (digest_id,))
    conn.commit()
    return SendResult("sent", messages=sent_count, digest_date=date)


def send_digest(
    conn: sqlite3.Connection,
    catalog: Catalog,
    now: datetime,
    window_hours: float,
    client: TelegramClient,
    chat_id: str,
    force: bool = False,
    with_card: bool = True,
    webapp_url: str = "",
    owner: str = "",
    enrich: bool = False,
) -> SendResult:
    """Prepare and deliver in one go (local runs). The workflow runs the two halves around the site deploy."""
    with tempfile.TemporaryDirectory() as tmp:
        result = prepare_digest(conn, catalog, now, window_hours, Path(tmp), force=force, with_card=with_card,
                                webapp_url=webapp_url, owner=owner, enrich=enrich)
        if result.status == "already_sent":
            return result
        return deliver_digest(conn, client, chat_id, Path(tmp), webapp_url=webapp_url)
