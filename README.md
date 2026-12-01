# Morning Brief

A personal news briefing that reads 70+ trusted sources overnight and delivers the stories worth your time to Telegram every morning at 07:15 IST, with a Mini App to read or listen to them.

**Live app:** https://chaithu5.github.io/morning-brief/

## What it does

- **Collects** RSS and JSON feeds across cyber security, AI, India, tech, stocks, markets, space and world news (`config/sources.yaml`).
- **Ranks** every story with a deterministic, explainable score: source trust, category weight, signal words (exploited, zero-day, breach, IPO and so on), freshness and how many outlets carry it. No LLM decides what you see.
- **Removes noise:** stories below a category's bar are dropped, the same event reported in different words is merged into one card, and anything already sent is never shown again.
- **Delivers** a summary card to Telegram, with a button that opens the Mini App.
- **Mini App:** sections with "New to you" markers, saved stories, a 15-day archive, light and dark themes, and a narrated briefing (plus a short read-out per section).
- **Refresh every 4 hours (11:15, 15:15, 19:15, 23:15 IST):** the best stories published since the morning go into a "Since this morning" block. The morning briefing itself stays exactly as it was sent.

## How it runs

One GitHub Actions workflow (`.github/workflows/daily.yml`), every day of the year:

| When (IST) | Cron (UTC)   | What happens                                                                |
|------------|--------------|-----------------------------------------------------------------------------|
| 07:15      | `45 1 * * *` | Fetch the feeds, build the briefing, publish the site, then send to Telegram |
| 07:45, 08:15 | `15 2` / `45 2` | Same briefing path, as a backup if GitHub skipped the earlier tick. Send is once per day, so this is a no-op when 07:15 already delivered |
| 11:15, 15:15, 19:15, 23:15 | `45 5,9,13,17 * * *` | Fetch the feeds, add the top new stories to today's page (no message) |

- The workflow has four jobs: **build**, then **deploy** to GitHub Pages, then **send**, plus an **alert** if anything fails.
- The Telegram message goes out only once the new page is live.
- Sending is idempotent per day, so a re-run never sends twice.
- State (the SQLite database and the published archive) lives on a separate `state` branch, never mixed with the code.

## Security

- Secrets (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`) exist only as GitHub Actions secrets or in a local `.env`, which is gitignored. Neither the repository nor the web app ever contains them.
- Workflow permissions default to none and each job asks only for what it needs.
- Every Action is pinned to a full commit SHA, and Dependabot keeps those pins up to date.
- Only the send and alert jobs can see the Telegram secrets.
- The web app is a single static file. Its only outside script is Telegram's official Mini App script, which loads only inside Telegram.
- The app is published with a Content-Security-Policy that allows only its own scripts (by hash), its own files and that Telegram script. Story links are checked before they open.
- Dependabot security alerts, secret scanning and push protection are on. See [SECURITY.md](SECURITY.md) to report an issue.

Licensed under the [MIT License](LICENSE).

## Run it locally

```bash
uv sync
cp .env.example .env                  # add TELEGRAM_BOT_TOKEN
uv run curated-news get-chat-id       # after sending your bot a message; saves the chat id to .env
uv run curated-news ingest            # fetch the feeds
uv run curated-news digest            # dry run: print today's briefing
uv run curated-news digest --export   # write the Mini App data to site/data
cd site && python3 -m http.server     # preview the app at http://localhost:8000
uv run pytest -q                      # tests
```

Other commands: `status` (health of each source), `audio` (voice the briefing), `refresh` (add new stories to today's page) and `prune` (delete old articles). Run `uv run curated-news --help` for the full list.

## Layout

```
config/sources.yaml      sources, categories, signals and ranking settings
src/curated_news/
  ingest/                fetch and normalise feeds
  ranking/select.py      scoring, clustering, merging duplicates, selection
  compose/               Telegram card image and caption
  deliver/               Telegram client
  export.py, refresh.py  Mini App data: the morning build and the 4-hourly additions
  csp.py                 Content-Security-Policy added to the page at deploy time
  audio.py               narration (Edge neural voice)
site/index.html          the Mini App
tests/                   pytest suite
```
