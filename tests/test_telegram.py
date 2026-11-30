import pytest

from curated_news.deliver.telegram import MAX_LEN, TelegramClient, TelegramError


def test_requires_token():
    with pytest.raises(TelegramError):
        TelegramClient("")


def test_rejects_overlong_message():
    client = TelegramClient("dummy")
    with pytest.raises(TelegramError):
        client.send_message("1", "x" * (MAX_LEN + 1))
