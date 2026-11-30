from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT / ".env"
SOURCES_FILE = ROOT / "config" / "sources.yaml"
DB_PATH = ROOT / "data" / "curated_news.db"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    owner_name: str = "Chaithu"  # greeting on the image and in the Mini App
    voice: str = "en-US-AvaMultilingualNeural"  # neural voice for the spoken briefing (edge-tts voice name)
    webapp_url: str = ""  # https URL of the hosted site/ (Mini App); empty = chat-only


def get_settings() -> Settings:
    return Settings()
