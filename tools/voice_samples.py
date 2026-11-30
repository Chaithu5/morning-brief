"""Render the same short briefing in several voices / delivery styles so one can be picked by ear.

    uv run python tools/voice_samples.py        # writes site/voices/*.mp3
"""

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from curated_news.audio import ADDRESS, STYLES, _synthesize_segments  # noqa: E402

AVA, AVA_OLD = "en-US-AvaMultilingualNeural", "en-US-AvaNeural"


def _style(**over):
    """STYLES with some entries replaced: kind -> (pitch, rate)."""
    return {**STYLES, **over}


# (id, voice, delivery, title, note). Delivery is (pitch, rate) per kind of line.
SAMPLES = [
    ("A", AVA, STYLES, "A \u00b7 Your pick (current)", "The voice you chose, with the delivery used so far"),
    ("A1", AVA, _style(warm=("+2Hz", "+0%"), label=("+1Hz", "+4%"), head=("-1Hz", "+6%"), body=("-3Hz", "+2%"), close=("+2Hz", "-2%")),
     "A1 \u00b7 Calmer and warmer", "Slightly lower and slower; a relaxed, reassuring morning read"),
    ("A2", AVA, _style(warm=("+5Hz", "+8%"), label=("+4Hz", "+12%"), head=("+2Hz", "+14%"), body=("-1Hz", "+8%"), close=("+5Hz", "+4%")),
     "A2 \u00b7 Brighter and livelier", "Higher and quicker; upbeat and energetic"),
    ("A3", AVA, _style(warm=("+6Hz", "+2%"), label=("+3Hz", "+10%"), head=("+1Hz", "+14%"), body=("-5Hz", "+2%"), close=("+6Hz", "+0%")),
     "A3 \u00b7 More expressive", "Bigger ups and downs between headline and detail; the most 'human' rise and fall"),
    ("A4", AVA, {k: ("+0Hz", "+8%") for k in STYLES}, "A4 \u00b7 Steady and professional", "Almost no pitch change; a calm newsreader with the least emotion"),
    ("A5", AVA_OLD, STYLES, "A5 \u00b7 Ava, standard edition", "Same speaker family as A in its earlier version; slightly crisper, less breathy"),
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
    for sid, voice, styles, title, _ in SAMPLES:
        secs = await _synthesize_segments(lines, voice, out / f"{sid}.mp3", styles)
        print(sid, voice, f"{secs:.0f}s", title)


if __name__ == "__main__":
    asyncio.run(main())
