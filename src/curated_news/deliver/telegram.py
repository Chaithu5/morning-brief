"""Thin Telegram Bot API client (httpx only, full ownership)."""

import json

import httpx

API = "https://api.telegram.org"
MAX_LEN = 4096  # Telegram hard limit per message
MAX_CAPTION = 1024


class TelegramError(RuntimeError):
    pass


class TelegramClient:
    def __init__(self, token: str, timeout: float = 20.0):
        if not token:
            raise TelegramError("TELEGRAM_BOT_TOKEN is not set (check .env)")
        self._base = f"{API}/bot{token}"
        self._http = httpx.Client(timeout=timeout)

    def _call(self, method: str, payload: dict | None = None, files: dict | None = None) -> dict:
        try:
            if files:
                resp = self._http.post(f"{self._base}/{method}", data=payload or {}, files=files)
            else:
                resp = self._http.post(f"{self._base}/{method}", json=payload or {})
        except httpx.HTTPError as exc:
            # Don't leak the token (it is in the URL) via the exception text.
            raise TelegramError(f"network error calling {method}: {type(exc).__name__}") from None
        try:
            data = resp.json()
        except ValueError:
            raise TelegramError(f"{method} returned non-JSON (HTTP {resp.status_code})") from None
        if not data.get("ok"):
            raise TelegramError(f"{method} failed: {data.get('description', resp.status_code)}")
        return data["result"]

    def get_me(self) -> dict:
        return self._call("getMe")

    def get_updates(self) -> list[dict]:
        return self._call("getUpdates")

    def send_message(self, chat_id: str, text: str, parse_mode: str = "HTML", reply_markup: dict | None = None) -> dict:
        if len(text) > MAX_LEN:
            raise TelegramError(f"message too long ({len(text)} > {MAX_LEN}); split first")
        payload = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return self._call("sendMessage", payload)

    def send_photo(
        self, chat_id: str, png: bytes, caption: str = "", parse_mode: str = "HTML", reply_markup: dict | None = None
    ) -> dict:
        if len(caption) > MAX_CAPTION:
            raise TelegramError(f"caption too long ({len(caption)} > {MAX_CAPTION})")
        fields = {"chat_id": chat_id, "caption": caption, "parse_mode": parse_mode}
        if reply_markup:
            fields["reply_markup"] = json.dumps(reply_markup)  # multipart fields are strings
        return self._call(
            "sendPhoto",
            fields,
            files={"photo": ("briefing.png", png, "image/png")},
        )
