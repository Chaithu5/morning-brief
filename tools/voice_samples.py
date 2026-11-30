"""Render the same short briefing in several female voices so one can be picked by ear.

    uv run python tools/voice_samples.py        # writes site/voices/*.mp3
"""

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from curated_news.audio import ADDRESS, _synthesize_segments  # noqa: E402

VOICES = [  # (id, voice, accent, character)
    ("A", "en-US-AvaMultilingualNeural", "American", "Warm and expressive; the most human-sounding of the set"),
    ("B", "en-US-EmmaMultilingualNeural", "American", "Cheerful, clear, conversational"),
    ("C", "en-US-JennyNeural", "American", "Friendly and calm, easy to listen to for long stretches"),
    ("D", "en-US-AriaNeural", "American", "Confident, newsroom feel"),
    ("E", "en-GB-SoniaNeural", "British", "Polished and composed"),
    ("F", "en-IN-NeerjaNeural", "Indian", "The current voice: warm, handles Indian names and places naturally"),
    ("G", "en-IN-NeerjaExpressiveNeural", "Indian", "Same Indian accent, a little more expressive"),
    ("H", "en-AU-NatashaNeural", "Australian", "Bright and friendly"),
    ("I", "en-CA-ClaraNeural", "Canadian", "Soft, gentle and clear"),
]


def sample_lines() -> list[tuple[str, str]]:
    p = json.loads((ROOT / "site" / "data" / "latest.json").read_text())
    top = p["must_read"][0]
    return [
        ("warm", f"Hey {ADDRESS}, good evening. Settle in, here's your news for the day."),
        ("label", "Number one. Heads up, this one's urgent."),
        ("head", top["title"].rstrip(".") + "."),
        ("body", "A previously obscure outfit has claimed three hundred and sixty five victims in just ninety days, a sharp escalation in the pace of attacks."),
        ("label", "Next up, markets."),
        ("head", "The Nifty reclaims twenty six thousand, as foreign buying fuels a November rally."),
        ("close", f"And that's a wrap, {ADDRESS}. Everything else is waiting in the app. Have a great one."),
    ]


async def main() -> None:
    out = ROOT / "site" / "voices"
    out.mkdir(parents=True, exist_ok=True)
    lines = sample_lines()
    for vid, voice, _, _ in VOICES:
        secs = await _synthesize_segments(lines, voice, out / f"{vid}.mp3")
        print(vid, voice, f"{secs:.0f}s")


if __name__ == "__main__":
    asyncio.run(main())
