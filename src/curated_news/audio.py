"""Spoken briefing: a 3-5 minute script written from the day's digest, voiced by a free neural TTS voice.

The script is built deterministically from the exported Mini App payload (no LLM, no cost). `make_audio` turns it into an
MP3 next to the site, and the Mini App plays it with its own player. If synthesis is unavailable the page falls back to the
browser's built-in voice reading the same script, so a failure here never breaks the briefing.
"""

import asyncio
import hashlib
import html
import json
import logging
import re
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT_VOICE = "en-IN-NeerjaNeural"   # warm Indian-English female; handles names like Tata, SEBI, crore naturally
MAX_WORDS = 590   # measured: Neerja at +12% speaks ~2 words/second, so 590 words is about 4m50s
RATE = "+12%"      # slightly brisker than default; a briefing, not an audiobook
SECONDS_PER_WORD = 0.5                 # used only to estimate length when the TTS service gives no timing

_NUM = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"]
_SPOKEN_SECTION = {
    "cyber": "Cybersecurity",
    "ai": "AI and AI security",
    "india": "India",
    "tech": "Tech and chips",
    "stocks": "Indian stocks, IPOs and startups",
    "economy": "Global and US markets",
    "space": "Space",
    "world": "World and defence",
}
# (words per must-read summary, cyber items, cyber items with a summary, items per other section, words per summary there). Tried in order
# until the script fits MAX_WORDS, so a heavy news day gets tighter rather than longer.
_LEVELS = [(34, 5, 3, 3, 18), (30, 4, 2, 2, 14), (24, 3, 1, 2, 0), (18, 3, 0, 2, 0), (12, 2, 0, 1, 0)]

_URL = re.compile(r"https?://\S+|www\.\S+")
_JUNK = re.compile(r"[^\w\s.,;:!?'\"%$&()/\-\u2013\u2014\u2018\u2019\u201c\u201d+@#]")
_WS = re.compile(r"\s+")
_RS = re.compile(r"\bRs\.?\s?([\d][\d,\.]*)(\s*(?:crore|crores|lakh|lakhs|million|billion|thousand))?", re.I)


def speakable(text: str) -> str:
    """Make a headline or summary safe and pleasant to read aloud (no URLs, emoji, markup or 'Rs' read as letters)."""
    t = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    t = _URL.sub(" ", t)
    t = _RS.sub(lambda m: f"{m.group(1).rstrip('.,')}{m.group(2) or ''} rupees", t)
    t = re.sub(r"\bMn\b", "million", t)
    t = re.sub(r"\bBn\b", "billion", t)
    t = re.sub(r"\bvs\.?\b", "versus", t, flags=re.I)
    t = _JUNK.sub(" ", t)
    t = t.replace("\u2026", ".").replace("...", ".")
    return _WS.sub(" ", t).strip(" -\u2013\u2014:;,")


def _sentence(text: str) -> str:
    t = speakable(text)
    if not t:
        return ""
    return t if t[-1] in ".!?" else t + "."


_ABBR = re.compile(r"\b(U\.S|U\.K|U\.N|E\.U|Mr|Mrs|Ms|Dr|St|Inc|Ltd|Co|Corp|Jr|Sr)\.", re.I)


def _brief(text: str, max_words: int) -> str:
    """Whole sentences from `text`, up to max_words. Never a fragment: the exported summaries are clipped at ~240 characters
    (they end in an ellipsis), so a trailing partial sentence is dropped, and a first sentence that is too long is skipped."""
    raw = (text or "").strip()
    if not raw or max_words <= 0:
        return ""
    clipped = raw.endswith(("\u2026", "..."))
    t = _ABBR.sub(lambda m: m.group(1) + "\u2024", speakable(raw))  # keep "U.S." from looking like a sentence end
    parts = [s.replace("\u2024", ".") for s in re.split(r"(?<=[.!?])\s+", t) if s]
    if clipped and parts:
        parts = parts[:-1]  # the last sentence was cut off by the clip
    out: list[str] = []
    words = 0
    for part in parts:
        n = len(part.split())
        if words + n > max_words:
            break
        out.append(part)
        words += n
    return " ".join(out)


def _greeting(payload: dict) -> str:
    try:
        hour = int(str(payload.get("generated", "07:00"))[:2])
    except ValueError:
        hour = 7
    return "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"


def _compose(payload: dict, owner: str, level: tuple) -> str:
    must_words, cyber_n, cyber_sum, other_n, other_sum = level
    st = payload.get("stats", {})
    day = " ".join(str(payload.get("label", "")).split()[:3])  # "Monday, 30 November"
    who = f", {owner}" if owner else ""
    parts = [f"{_greeting(payload)}{who}. This is your briefing for {day}.",
             f"I looked through {st.get('scanned', 'hundreds of')} articles from {st.get('sources', 'many')} trusted sources. Here is what matters."]
    must = payload.get("must_read", [])
    if must:
        parts.append(f"First, the {len(must)} must reads." if len(must) > 1 else "First, the must read.")
        for k, it in enumerate(must, 1):
            urgent = "Urgent. " if it.get("tier") == 1 else ""
            parts.append(f"Number {_NUM[k] if k < len(_NUM) else k}. {urgent}{_sentence(it['title'])} {_brief(it.get('summary', ''), must_words)}".strip())
    parts.append("Now, the rest of today, section by section.")
    for sec in payload.get("sections", []):
        items = sec.get("items", [])
        if not items:
            continue
        main = sec["id"] == "cyber"
        n, with_summary = (cyber_n, cyber_sum) if main else (other_n, other_n if other_sum else 0)
        name = _SPOKEN_SECTION.get(sec["id"], str(sec.get("label", "")).title())
        lines = [f"{name}."]
        for k, it in enumerate(items[:n]):
            lead = "" if k == 0 else ("And finally, " if k == min(n, len(items)) - 1 and k >= 2 else ("Also, ", "Next, ", "And, ")[min(k, 3) - 1])
            body = _brief(it.get("summary", ""), 20 if main else other_sum) if k < with_summary else ""
            lines.append(f"{lead}{_sentence(it['title'])} {body}".strip())
        parts.append(" ".join(lines))
    parts.append(f"That is your briefing. The full stories, summaries and extra reading are in the app. Have a great day{who}.")
    return "\n\n".join(parts)


def build_script(payload: dict, owner: str = "") -> str:
    """The voiceover text: always within MAX_WORDS, tightening detail on heavy days."""
    owner = owner or payload.get("owner", "")
    script = ""
    for level in _LEVELS:
        script = _compose(payload, owner, level)
        if len(script.split()) <= MAX_WORDS:
            break
    return script


def _script_hash(script: str, voice: str) -> str:
    return hashlib.sha1(f"{voice}\n{RATE}\n{script}".encode()).hexdigest()[:12]


async def _synthesize(text: str, voice: str, out: Path, rate: str = RATE) -> float:
    import edge_tts  # imported lazily: only the audio step needs it

    seconds = 0.0
    tmp = out.with_suffix(".part")
    comm = edge_tts.Communicate(text, voice, rate=rate)
    with tmp.open("wb") as f:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] in ("WordBoundary", "SentenceBoundary"):
                seconds = max(seconds, (chunk["offset"] + chunk["duration"]) / 1e7)  # 100 ns units
    if tmp.stat().st_size < 10_000:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("voice service returned no audio")
    tmp.replace(out)
    return seconds


def make_audio(site_dir: Path, voice: str = DEFAULT_VOICE, force: bool = False, synth=None) -> dict | None:
    """Voice today's briefing. Returns the `audio` info stored in the site JSON, or None when there is nothing to voice."""
    data_dir = site_dir / "data"
    latest = data_dir / "latest.json"
    if not latest.exists():
        return None
    payload = json.loads(latest.read_text())
    script = payload.get("script")
    if not script:
        return None
    date = payload["date"]
    out = site_dir / "audio" / f"{date}.mp3"
    digest = _script_hash(script, voice)
    current = payload.get("audio") or {}
    if out.exists() and current.get("hash") == digest and not force:
        return current  # already voiced this exact script
    out.parent.mkdir(parents=True, exist_ok=True)
    last_error: Exception | None = None
    seconds = 0.0
    for attempt in range(3):
        try:
            seconds = (synth or (lambda t, v, o: asyncio.run(_synthesize(t, v, o, RATE))))(script, voice, out)
            last_error = None
            break
        except Exception as exc:  # network blips and rate limits: retry, then give up quietly
            last_error = exc
            log.warning("voice attempt %d failed: %s", attempt + 1, type(exc).__name__)
    if last_error is not None:
        raise last_error
    if not seconds:
        seconds = len(script.split()) * SECONDS_PER_WORD
    info = {"file": f"audio/{date}.mp3", "seconds": int(round(seconds)), "voice": voice, "hash": digest}
    payload["audio"] = info
    body = json.dumps(payload, ensure_ascii=False, indent=1)
    latest.write_text(body)
    (data_dir / f"{date}.json").write_text(body)
    return info
