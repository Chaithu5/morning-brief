"""Briefing image (PNG): the whole day at a glance, one block per section.

Telegram can't render SVG in messages, so we rasterize with Pillow. Fonts can't draw emoji, so the
design uses typography and colour only.
"""

import io
from datetime import datetime

from PIL import Image, ImageDraw, ImageFont

from curated_news.catalog import Catalog
from curated_news.ranking.select import NO_TIER, Digest, Story

W = 1080
PAD = 56
BG, PANEL, TEXT, MUTED, ACCENT = "#0b1220", "#141c2e", "#f1f5f9", "#8b9ab5", "#38bdf8"
TIER_COLOR = {1: "#ef4444", 2: "#f97316"}  # only urgent items get a colour; the rest stay calm
PER_SECTION = 3
_FONT_PATHS = [
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    for path in _FONT_PATHS:
        try:
            return ImageFont.truetype(path, size, index=1 if bold and path.endswith(".ttc") else 0)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_w: int, max_lines: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) <= max_w:
            line = trial
        else:
            lines.append(line)
            line = word
    lines.append(line)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(".,;:- ") + "\u2026"
    return lines


def _drawable(text: str) -> str:
    """Drop emoji / joiners the font can't render (they show as empty boxes)."""
    cleaned = "".join(ch for ch in text if ord(ch) < 0x2E80 and ch != "\u200d" and not 0x2190 <= ord(ch) <= 0x2BFF)
    return cleaned.lstrip(" :-|") or text


def _blocks(digest: Digest, catalog: Catalog | None) -> list[tuple[str, str, list[Story]]]:
    blocks = []
    if digest.must_read:
        blocks.append(("MUST READ", ACCENT, digest.must_read))
    for group_id, stories in digest.radar.items():
        label = catalog.groups.get(group_id, group_id) if catalog else group_id
        color = catalog.group_colors.get(group_id, ACCENT) if catalog else ACCENT
        blocks.append((label.upper(), color, stories[:PER_SECTION]))
    return blocks


def render_card(digest: Digest, when: datetime, catalog: Catalog | None = None) -> bytes:
    title_font, num_font = _font(30), _font(26, True)
    probe = ImageDraw.Draw(Image.new("RGB", (W, 10)))
    text_w = W - 2 * PAD - 90  # room for number column
    blocks = _blocks(digest, catalog)

    # lay out first (to know the height), then draw
    layout, y = [], 250
    for label, color, stories in blocks:
        y += 24
        header_y = y
        y += 58
        rows = []
        for n, s in enumerate(stories, 1):
            lines = _wrap(probe, _drawable(s.lead.title), title_font, text_w, 2)
            rows.append((n, s, lines, y))
            y += 42 * len(lines) + 20
        layout.append((label, color, header_y, rows))
    height = y + 70

    img = Image.new("RGB", (W, height), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 10, height], fill=ACCENT)
    d.text((PAD, 46), "CURATED NEWS", font=_font(56, True), fill=TEXT)
    d.text((PAD, 118), when.strftime("%A, %d %B %Y"), font=_font(30), fill=MUTED)
    n_stories = len(digest.must_read) + sum(len(v) for v in digest.radar.values())
    d.rounded_rectangle([PAD, 176, W - PAD, 232], radius=14, fill=PANEL)
    summary = f"{digest.scanned_articles} articles read   |   {n_stories} stories worth your time"
    d.text((PAD + 24, 190), summary, font=_font(26), fill=ACCENT)

    for label, color, header_y, rows in layout:
        d.rectangle([PAD, header_y + 4, PAD + 8, header_y + 40], fill=color)
        d.text((PAD + 24, header_y + 2), label, font=_font(30, True), fill=TEXT)
        for n, story, lines, ry in rows:
            d.text((PAD, ry + 2), str(n), font=num_font, fill=MUTED)
            urgent = TIER_COLOR.get(story.tier)
            if urgent:
                d.ellipse([PAD + 40, ry + 10, PAD + 54, ry + 24], fill=urgent)
            for i, line in enumerate(lines):
                d.text((PAD + 90, ry + i * 42), line, font=title_font, fill=TEXT)

    d.text((PAD, height - 52), "Tap the button below for the full briefing", font=_font(22), fill=MUTED)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
