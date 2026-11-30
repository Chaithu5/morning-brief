# Curated News

Personal auto-curated daily news briefing delivered via Telegram. See [PLAN.md](PLAN.md).

## Setup

```bash
uv sync
cp .env.example .env   # then paste TELEGRAM_BOT_TOKEN into .env
```

## Telegram bring-up

1. Create a bot with @BotFather, put the token in `.env`.
2. Open your bot in Telegram, press Start, send "hi".
3. Find your chat ID (saved to `.env` for you):

```bash
uv run curated-news get-chat-id
```

4. Send a test message:

```bash
uv run curated-news telegram-test
```
