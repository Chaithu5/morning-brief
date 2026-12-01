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
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT_VOICE = "en-US-AvaMultilingualNeural"   # warm, expressive American female (picked by ear from nine candidates)
MAX_WORDS = 780   # about 5m45s at this voice's pace (~2.2 words a second): the briefing never runs past six minutes
MAX_SECTION_WORDS = 650   # a section read-out stays under about five minutes, however many stories it holds
RATE = "+12%"      # slightly brisker than default; a briefing, not an audiobook
ADDRESS = "boss"   # how the voice addresses you

# Delivery per kind of line, as (pitch, rate). Varying these a little from line to line is what stops a TTS voice sounding flat:
# greetings are brighter, the headline carries the energy, the supporting detail is softer and slower.
STYLES = {  # picked by ear: "more expressive", with a wide gap between the headline and the detail under it
    "warm": ("+6Hz", "+2%"),
    "label": ("+3Hz", "+10%"),
    "head": ("+1Hz", "+14%"),
    "body": ("-5Hz", "+2%"),
    "close": ("+6Hz", "+0%"),
}
SECONDS_PER_WORD = 0.45                # used only to estimate length when the TTS service gives no timing

_SPOKEN_SECTION = {
    "cyber": "cybersecurity",
    "ai": "AI and AI security",
    "india": "India",
    "tech": "tech and chips",
    "stocks": "Indian stocks, IPOs and startups",
    "economy": "global and US markets",
    "space": "space",
    "world": "world and defence",
    "since": "what's new since this morning",
}
# (words per must-read summary, cyber items, cyber items with a summary, items per other section, words per summary there). Tried in order
# until the script fits MAX_WORDS, so a heavy news day gets tighter rather than longer.
_LEVELS = [(40, 6, 4, 4, 22), (34, 5, 3, 3, 18), (30, 4, 2, 2, 14), (24, 3, 1, 2, 0), (18, 3, 0, 2, 0), (12, 2, 0, 1, 0)]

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


_NUMW = ["", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
_OPENERS = {
    "morning": ["Hey {a}! Good morning. Coffee in hand? Here's your news for the day.",
                "Morning, {a}. Let's see what the world got up to overnight.",
                "Hey {a}, rise and shine. Here's your news for the day."],
    "afternoon": ["Hey {a}, good afternoon. Here's your news for the day.",
                  "Afternoon, {a}. Got a minute? Here's what you need to know."],
    "evening": ["Hey {a}, good evening. Settle in, here's your news for the day.",
                "Evening, {a}. Here's what moved today."],
    "night": ["Hey {a}, burning the midnight oil? Here's your news for the day."],
}
_CLOSERS = ["And that's your news for the day, {a}. The full stories are in the app. Go get 'em.",
            "That's the lot for today, {a}. Stay sharp out there.",
            "And that's a wrap, {a}. Everything else is waiting in the app. Have a great one."]
_CONNECT = ["Now, ", "Next up, ", "Moving on, ", "Over to ", "Turning to ", "And now, "]
_ENTRY = ("Also, ", "Next, ", "And, ")


def _period(payload: dict) -> str:  # noqa: ARG001
    hour = datetime.now(timezone(timedelta(hours=5, minutes=30))).hour
    return "morning" if hour < 12 else "afternoon" if hour < 17 else "evening" if hour < 22 else "night"


def _pick(options: list[str], payload: dict, salt: int = 0) -> str:
    """Deterministic variety: the same day always gets the same wording, different days get different wording."""
    digits = re.sub(r"\D", "", str(payload.get("date", "0"))) or "0"
    return options[(int(digits) + salt) % len(options)]


def _compose(payload: dict, address: str, level: tuple) -> list[tuple[str, str, str | None]]:
    """(style, text, url of the story the line is about, or None) per spoken line."""
    must_words, cyber_n, cyber_sum, other_n, other_sum = level
    st = payload.get("stats", {})
    day = " ".join(str(payload.get("label", "")).split()[:3])  # "Monday, 30 November"
    seg: list[tuple[str, str, str | None]] = []
    add = lambda style, text, url=None: seg.append((style, " ".join(text.split()), url)) if text.strip() else None

    add("warm", _pick(_OPENERS[_period(payload)], payload).format(a=address))
    add("head", f"It's {day}. I went through {st.get('scanned', 'hundreds of')} articles from {st.get('sources', 'many')} trusted sources, "
                f"and kept what matters.")
    must = payload.get("must_read", [])
    if must:
        n = len(must)
        add("label", f"Let's start with the {_NUMW[n] if n < len(_NUMW) else n} must reads." if n > 1 else "Let's start with the must read.")
        for k, it in enumerate(must, 1):
            add("label", f"Number {_NUMW[k] if k < len(_NUMW) else k}." + (" Heads up, this one's imperative." if it.get("tier") == 1 else ""), it.get("url"))
            add("head", _sentence(it["title"]), it.get("url"))
            add("body", _brief(it.get("summary", ""), must_words), it.get("url"))
    add("label", "That's the must reads. Now, the rest of the day, section by section.")
    for si, sec in enumerate(payload.get("sections", [])):
        items = sec.get("items", [])
        if not items:
            continue
        main = sec["id"] == "cyber"
        n, with_summary = (cyber_n, cyber_sum) if main else (other_n, other_n if other_sum else 0)
        name = _SPOKEN_SECTION.get(sec["id"], str(sec.get("label", "")).lower())
        add("label", "First up, cybersecurity." if main else _pick(_CONNECT, payload, si) + name + ".")
        for k, it in enumerate(items[:n]):
            last = k == min(n, len(items)) - 1
            lead = "" if k == 0 else ("And finally, " if last and k >= 2 else _ENTRY[min(k, 3) - 1])
            add("head", lead + _sentence(it["title"]), it.get("url"))
            if k < with_summary:
                add("body", _brief(it.get("summary", ""), 20 if main else other_sum), it.get("url"))
    add("close", _pick(_CLOSERS, payload, 1).format(a=address))
    return seg


def build_voice(payload: dict, address: str = ADDRESS) -> list[tuple[str, str, str | None]]:
    """The voiceover as (style, text, story url) lines: always within MAX_WORDS, tightening detail on heavy days."""
    seg: list[tuple[str, str, str | None]] = []
    for level in _LEVELS:
        seg = _compose(payload, address or ADDRESS, level)
        if sum(len(text.split()) for _, text, _ in seg) <= MAX_WORDS:
            break
    return seg


_SECTION_SUMMARY_WORDS = (30, 24, 18, 12, 0)  # tried in order until every story in the section fits MAX_SECTION_WORDS


def _number(k: int) -> str:
    return _NUMW[k] if k < len(_NUMW) else str(k)


def build_section_voice(sec: dict, address: str = ADDRESS) -> list[tuple[str, str, str | None]]:
    """Every story in one section, numbered and kept brief, as (style, text, story url) lines."""
    items = sec.get("items", [])
    if not items:
        return []
    name = _SPOKEN_SECTION.get(sec["id"], str(sec.get("label", "")).lower())
    n = len(items)
    seg: list[tuple[str, str, str | None]] = []
    for words in _SECTION_SUMMARY_WORDS:
        seg = []
        add = lambda style, text, url=None: seg.append((style, " ".join(text.split()), url)) if text.strip() else None
        add("warm", f"Here's {name}, {address or ADDRESS}. {_number(n).capitalize()} {'story' if n == 1 else 'stories'}, in brief.")
        last_sub = None
        for k, it in enumerate(items, 1):
            url, sub = it.get("url"), it.get("sub")
            if sub and sub != last_sub and len({x.get("sub") for x in items}) > 1:
                add("label", ("Starting with " if last_sub is None else "Now, ") + sub.replace("&", "and").lower() + ".", url)
            last_sub = sub or last_sub
            add("label", f"Number {_number(k)}.", url)
            add("head", _sentence(it["title"]), url)
            add("body", _brief(it.get("summary", ""), words), url)
        add("close", f"That's all for {name}. The full stories are in the app.")
        if sum(len(text.split()) for _, text, _ in seg) <= MAX_SECTION_WORDS:
            break
    return seg


def build_segments(payload: dict, address: str = ADDRESS) -> list[tuple[str, str]]:
    return [(style, text) for style, text, _ in build_voice(payload, address)]


def build_script(payload: dict, address: str = ADDRESS) -> str:
    """Plain text of the voiceover (one line per spoken segment); also what the device-voice fallback reads."""
    return "\n".join(text for _, text in build_segments(payload, address))


def _script_hash(segments: list, voice: str) -> str:
    body = "\n".join(f"{style}|{text}" for style, text in segments)
    return hashlib.sha1(f"{voice}\n{RATE}\n{body}".encode()).hexdigest()[:12]


async def _speak(text: str, voice: str, pitch: str, rate: str) -> bytes:
    import edge_tts  # imported lazily: only the audio step needs it

    buf = bytearray()
    async for chunk in edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).stream():
        if chunk["type"] == "audio":
            buf += chunk["data"]
    if len(buf) < 500:
        raise RuntimeError("voice service returned no audio")
    return bytes(buf)


async def _synthesize_segments(segments: list, voice: str, out: Path, styles: dict | None = None) -> tuple[float, list[float]]:
    """Voice every line with its own pitch and pace, then join the MP3 streams (they share one encoding, so they concatenate cleanly).
    Returns the total length and each line's length in seconds."""
    gate = asyncio.Semaphore(4)

    async def one(style: str, text: str) -> bytes:
        table = styles or STYLES
        pitch, rate = table.get(style, table["body"])
        for attempt in range(3):
            try:
                async with gate:
                    return await _speak(text, voice, pitch, rate)
            except Exception:
                if attempt == 2:
                    raise
                await asyncio.sleep(1.5 * (attempt + 1))
        raise RuntimeError("unreachable")

    parts = await asyncio.gather(*(one(s, t) for s, t in segments))
    tmp = out.with_suffix(".part")
    tmp.write_bytes(b"".join(parts))
    tmp.replace(out)
    seconds = lambda n: n * 8 / 48_000  # the service streams constant 48 kbps audio
    return seconds(out.stat().st_size), [seconds(len(p)) for p in parts]


def _marks(durations: list[float], urls: list) -> list:
    """[start second, story url or None] whenever the story being read changes: drives the on-screen follow-along."""
    marks, t, last = [], 0.0, object()
    for d, url in zip(durations, urls):
        if url != last:
            marks.append([round(t, 2), url])
            last = url
        t += d
    return marks


def _voice_file(segments: list, urls: list, voice: str, out: Path, current: dict, force: bool, synth) -> dict:
    """Voice one script into `out` (skipped when that exact script is already there). Returns its `audio` info."""
    script = "\n".join(text for _, text in segments)
    digest = _script_hash(segments, voice)
    if out.exists() and current.get("hash") == digest and "marks" in current and not force:
        return current  # already voiced this exact script
    out.parent.mkdir(parents=True, exist_ok=True)
    last_error: Exception | None = None
    seconds, durations = 0.0, []
    for attempt in range(3):
        try:
            result = (synth or (lambda t, v, o: asyncio.run(_synthesize_segments(segments, v, o))))(script, voice, out)
            seconds, durations = result if isinstance(result, tuple) else (result, [])
            last_error = None
            break
        except Exception as exc:  # network blips and rate limits: retry, then give up quietly
            last_error = exc
            log.warning("voice attempt %d failed: %s", attempt + 1, type(exc).__name__)
    if last_error is not None:
        raise last_error
    if not seconds:
        seconds = len(script.split()) * SECONDS_PER_WORD
    return {"file": f"audio/{out.name}", "seconds": round(seconds), "voice": voice, "hash": digest,
            "marks": _marks(durations, urls) if len(durations) == len(segments) else []}


def _save(payload: dict, data_dir: Path) -> None:
    body = json.dumps(payload, ensure_ascii=False, indent=1)
    (data_dir / "latest.json").write_text(body)
    (data_dir / f"{payload['date']}.json").write_text(body)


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
    out = site_dir / "audio" / f"{payload['date']}.mp3"
    segments = [tuple(s) for s in payload.get("script_segments") or []] or [("body", ln) for ln in script.split("\n") if ln.strip()]
    urls = payload.get("script_urls") or [None] * len(segments)
    info = _voice_file(segments, urls, voice, out, payload.get("audio") or {}, force, synth)
    payload["audio"] = info
    _save(payload, data_dir)
    return info


def make_section_audio(site_dir: Path, voice: str = DEFAULT_VOICE, force: bool = False, synth=None) -> dict:
    """Voice each section's read-out (one MP3 per section). A section that fails is left out; its play button
    falls back to the device voice. Returns {section id: audio info}."""
    data_dir = site_dir / "data"
    latest = data_dir / "latest.json"
    if not latest.exists():
        return {}
    payload = json.loads(latest.read_text())
    scripts = payload.get("section_voice") or {}
    current = payload.get("section_audio") or {}
    done: dict = {}
    payload["section_audio"] = done
    for sid, lines in scripts.items():
        segments, urls = [(style, text) for style, text, _ in lines], [url for _, _, url in lines]
        try:
            done[sid] = _voice_file(segments, urls, voice, site_dir / "audio" / f"{payload['date']}-{sid}.mp3",
                                    current.get(sid) or {}, force, synth)
        except Exception as exc:
            log.warning("section %s not voiced: %s", sid, type(exc).__name__)
        _save(payload, data_dir)  # after every section, so a run cut short by its time limit keeps what it finished
    _save(payload, data_dir)
    return done
