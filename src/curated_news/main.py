import argparse
import html
import logging
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from curated_news.catalog import load_catalog
from curated_news.config import DB_PATH, ENV_FILE, get_settings
from curated_news.db.connection import connect
from curated_news.deliver.telegram import TelegramClient, TelegramError
from curated_news.delivery_service import OUTBOX_FILE, deliver_digest, prepare_digest, render, send_digest
from curated_news.ingest.runner import run_ingest
from curated_news.ranking.select import build_digest

IST = ZoneInfo("Asia/Kolkata")


def _save_chat_id(chat_id: str) -> None:
    text = ENV_FILE.read_text() if ENV_FILE.exists() else ""
    line = f"TELEGRAM_CHAT_ID={chat_id}"
    if re.search(r"^TELEGRAM_CHAT_ID=.*$", text, flags=re.M):
        text = re.sub(r"^TELEGRAM_CHAT_ID=.*$", line, text, flags=re.M)
    else:
        text = text.rstrip("\n") + ("\n" if text else "") + line + "\n"
    ENV_FILE.write_text(text)


def cmd_get_chat_id(_: argparse.Namespace) -> int:
    client = TelegramClient(get_settings().telegram_bot_token)
    me = client.get_me()
    print(f"Bot OK: @{me['username']}")
    chats = {}
    for update in client.get_updates():
        chat = (update.get("message") or {}).get("chat")
        if chat and chat.get("type") == "private":
            chats[chat["id"]] = chat.get("first_name", "")
    if not chats:
        print(f"No messages found. Open @{me['username']} in Telegram, press Start, send 'hi', then re-run.")
        return 1
    chat_id, name = next(iter(chats.items()))
    _save_chat_id(str(chat_id))
    print(f"Found private chat with {name!r}; saved TELEGRAM_CHAT_ID to .env")
    return 0


def cmd_telegram_test(_: argparse.Namespace) -> int:
    s = get_settings()
    if not s.telegram_chat_id:
        print("TELEGRAM_CHAT_ID missing. Run: uv run curated-news get-chat-id")
        return 1
    now = datetime.now(IST).strftime("%a %d %b %Y, %H:%M IST")
    text = (
        "<b>Curated News</b> is alive \u2705\n"
        f"{now}\n\n"
        "<b>Cyber</b>\n"
        '\u2022 <a href="https://www.cisa.gov/cybersecurity-advisories/alerts.xml">Sample item</a> \u2014 CISA\n\n'
        "<i>Pipeline test message.</i>"
    )
    result = TelegramClient(s.telegram_bot_token).send_message(s.telegram_chat_id, text)
    print(f"Sent. message_id={result['message_id']}")
    return 0


def cmd_ingest(_: argparse.Namespace) -> int:
    conn = connect()
    results = run_ingest(conn, load_catalog())
    ok = [r for r in results if not r.error]
    new_total = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
    print(f"Feeds ok: {len(ok)}/{len(results)} | articles in DB: {new_total}")
    for r in results:
        if r.error:
            print(f"  FAIL {r.source.id}: {r.error}")
    return 0


def cmd_status(_: argparse.Namespace) -> int:
    conn = connect()
    rows = conn.execute(
        """SELECT s.id, s.category, s.enabled, s.consecutive_failures, s.last_success_at, s.last_error,
                  (SELECT COUNT(*) FROM articles a WHERE a.source_id = s.id) AS n
           FROM sources s ORDER BY s.consecutive_failures DESC, s.category, s.id"""
    ).fetchall()
    if not rows:
        print("No sources yet. Run: uv run curated-news ingest")
        return 0
    print(f"{'source':<16}{'category':<13}{'articles':>8}  {'fails':>5}  last_success / error")
    for r in rows:
        tail = (r["last_error"] or r["last_success_at"] or "never")[:70]
        flag = "" if r["enabled"] else " (disabled)"
        print(f"{r['id']:<16}{r['category']:<13}{r['n']:>8}  {r['consecutive_failures']:>5}  {tail}{flag}")
    return 0


def cmd_digest(args: argparse.Namespace) -> int:
    catalog = load_catalog()
    conn = connect()
    now = datetime.now(timezone.utc)
    outbox = DB_PATH.parent / "outbox"
    if args.prepare:
        s = get_settings()
        result = prepare_digest(conn, catalog, now, args.hours, outbox, force=args.force, with_card=not args.no_card,
                                webapp_url=s.webapp_url, owner=s.owner_name, enrich=True)
        if result.status == "already_sent":
            print(f"Digest for {result.digest_date} was already sent. Use --force to rebuild and re-send.")
        else:
            print(f"Prepared the digest for {result.digest_date}; it is sent by `digest --deliver`.")
        return 0
    if args.deliver:
        s = get_settings()
        if not s.telegram_chat_id:
            print("TELEGRAM_CHAT_ID missing. Run: uv run curated-news get-chat-id")
            return 1
        if not (outbox / OUTBOX_FILE).exists():
            print("Nothing prepared to send (today's digest was already sent, or `digest --prepare` did not run).")
            return 0
        result = deliver_digest(conn, TelegramClient(s.telegram_bot_token), s.telegram_chat_id, outbox, webapp_url=s.webapp_url)
        print(f"Digest for {result.digest_date}: {result.status} ({result.messages} message(s)).")
        return 0
    if args.send:
        s = get_settings()
        if not s.telegram_chat_id:
            print("TELEGRAM_CHAT_ID missing. Run: uv run curated-news get-chat-id")
            return 1
        result = send_digest(conn, catalog, now, args.hours, TelegramClient(s.telegram_bot_token),
                             s.telegram_chat_id, force=args.force, with_card=not args.no_card, webapp_url=s.webapp_url, owner=s.owner_name, enrich=True)
        if result.status == "already_sent":
            print(f"Digest for {result.digest_date} was already sent. Use --force to rebuild and re-send.")
        else:
            print(f"Sent {result.messages} message(s) for {result.digest_date}.")
        return 0

    digest = build_digest(conn, catalog, now, args.hours, exclude_sent=not args.include_sent, enrich=True)  # dry-run: nothing persisted
    messages = render(digest, catalog, now)
    n_radar = sum(len(v) for v in digest.radar.values())
    print(f"[dry-run] scanned {digest.scanned_articles} articles / {digest.scanned_sources} sources -> "
          f"{len(digest.must_read)} must-read, {n_radar} radar, {len(digest.also)} also; "
          f"{len(messages)} message(s)\n")
    for i, msg in enumerate(messages, 1):
        print(f"--- message {i}/{len(messages)} ({len(msg)} chars) ---")
        print(html.unescape(re.sub(r"<[^>]+>", "", msg)))
        print()
    if args.export:
        import json

        from curated_news.export import SITE_DIR, digest_payload, write_site
        from curated_news.refresh import carry_since
        day = SITE_DIR / "data" / f"{now.astimezone(IST).date().isoformat()}.json"
        previous = json.loads(day.read_text()) if day.exists() else None
        payload = digest_payload(digest, catalog, now.astimezone(IST), now, get_settings().owner_name)
        path = write_site(carry_since(payload, previous))
        print(f"Mini App data written to {path}")
    if args.save_card:
        from curated_news.compose.card import render_card
        Path(args.save_card).write_bytes(render_card(digest, now.astimezone(IST), catalog, get_settings().owner_name))
        print(f"Header card saved to {args.save_card}")
    return 0


def cmd_audio(args: argparse.Namespace) -> int:
    """Voice today's briefing (MP3 for the Mini App). Never fatal: the text briefing does not depend on it."""
    from curated_news.audio import make_audio, make_section_audio
    from curated_news.export import SITE_DIR

    voice = args.voice or get_settings().voice
    if args.sections:
        try:
            done = make_section_audio(SITE_DIR, voice=voice, force=args.force)
        except Exception as exc:
            print(f"Section voices skipped: {type(exc).__name__}: {exc}")
            return 0
        print(f"Section voices ready: {', '.join(f'{k} {v['seconds']}s' for k, v in done.items()) or 'none'}")
        return 0
    try:
        info = make_audio(SITE_DIR, voice=voice, force=args.force)
    except Exception as exc:
        print(f"Voice briefing skipped: {type(exc).__name__}: {exc}")
        return 0
    if info is None:
        print("Nothing to voice yet (run `digest --send` or `digest --export` first).")
    else:
        print(f"Voice briefing ready: {info['file']} (~{info['seconds'] // 60} min {info['seconds'] % 60:02d} s, {info['voice']})")
    return 0


def cmd_refresh(args: argparse.Namespace) -> int:
    """Add the best stories published since the morning briefing to today's page. Sends nothing."""
    from curated_news.refresh import refresh_site

    added = refresh_site(connect(), load_catalog(), datetime.now(timezone.utc), args.hours)
    if added is None:
        print("Nothing to refresh: today's briefing has not been sent yet.")
    else:
        print(f"Added {len(added)} new stor{'y' if len(added) == 1 else 'ies'} since this morning" + "".join(f"\n  \u2022 {t}" for t in added))
    return 0


def cmd_csp(args: argparse.Namespace) -> int:
    """Add the Content-Security-Policy to the Mini App before it is published."""
    from curated_news.csp import harden
    from curated_news.export import SITE_DIR

    print(harden(SITE_DIR / "index.html"))
    return 0


def cmd_prune(args: argparse.Namespace) -> int:
    """Delete old articles that were never shown. Shown ones stay: the sent-ledger needs them."""
    conn = connect()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=args.days)).isoformat(timespec="seconds")
    cur = conn.execute(
        "DELETE FROM articles WHERE published_at < ? AND id NOT IN (SELECT article_id FROM digest_items)", (cutoff,)
    )
    conn.commit()
    conn.execute("VACUUM")
    print(f"Pruned {cur.rowcount} article(s) older than {args.days} days.")
    return 0


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(prog="curated-news")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("get-chat-id", help="discover your chat id after messaging the bot").set_defaults(func=cmd_get_chat_id)
    sub.add_parser("telegram-test", help="send a test message").set_defaults(func=cmd_telegram_test)
    sub.add_parser("ingest", help="fetch all enabled feeds into the DB").set_defaults(func=cmd_ingest)
    sub.add_parser("status", help="per-source health").set_defaults(func=cmd_status)
    p_audio = sub.add_parser("audio", help="voice today's briefing as an MP3 for the Mini App (needs a prior digest export)")
    p_audio.add_argument("--voice", default="", help="edge-tts voice name (default from VOICE in .env)")
    p_audio.add_argument("--force", action="store_true", help="re-synthesise even if today's audio is current")
    p_audio.add_argument("--sections", action="store_true", help="voice each section's read-out instead of the main briefing")
    p_audio.set_defaults(func=cmd_audio)
    p_refresh = sub.add_parser("refresh", help="add the best stories since this morning to today's page (sends nothing)")
    p_refresh.add_argument("--hours", type=float, default=36)
    p_refresh.set_defaults(func=cmd_refresh)
    sub.add_parser("csp", help="add the Content-Security-Policy to site/index.html (run before publishing)").set_defaults(func=cmd_csp)
    p_prune = sub.add_parser("prune", help="delete old, never-shown articles")
    p_prune.add_argument("--days", type=int, default=21)
    p_prune.set_defaults(func=cmd_prune)
    p_digest = sub.add_parser("digest", help="build the briefing (prints a dry-run; --send delivers it)")
    p_digest.add_argument("--hours", type=float, default=36, help="lookback window (default 36)")
    p_digest.add_argument("--send", action="store_true", help="deliver to Telegram (once per IST day)")
    p_digest.add_argument("--prepare", action="store_true", help="build and record today's digest and the site data; send nothing")
    p_digest.add_argument("--deliver", action="store_true", help="send what --prepare left in data/outbox (once per IST day)")
    p_digest.add_argument("--force", action="store_true", help="with --send/--prepare: rebuild and re-send today's digest")
    p_digest.add_argument("--include-sent", action="store_true", help="dry-run: ignore the sent ledger (design preview)")
    p_digest.add_argument("--export", action="store_true", help="dry-run: also write site/data/*.json")
    p_digest.add_argument("--no-card", action="store_true", help="with --send: skip the header image")
    p_digest.add_argument("--save-card", metavar="PATH", help="dry-run: also write the header card PNG")
    p_digest.set_defaults(func=cmd_digest)
    args = parser.parse_args()
    try:
        sys.exit(args.func(args))
    except TelegramError as exc:
        print(f"Error: {exc}")
        sys.exit(2)


if __name__ == "__main__":
    main()
