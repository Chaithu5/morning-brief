"""Morning "front page" image (PNG), 1080x1350 (4:5).

Design rule: readable without zooming. Telegram shows photos about phone-width, so body text is large
and there are only five headlines on it. The rest of the day is a strip of section tiles (name + count);
the full list lives in the Mini App. Fonts can't draw emoji, so it's typography and colour only.
"""

import io
from datetime import datetime

from PIL import Image, ImageDraw, ImageFont

from curated_news.catalog import Catalog
from curated_news.ranking.select import Digest

W, MIN_H = 1080, 1350
PAD = 56
BG, PANEL, TEXT, MUTED, ACCENT = "#0b1220", "#141c2e", "#f1f5f9", "#8b9ab5", "#38bdf8"
URGENT = {1: "#ef4444", 2: "#f97316"}
SHORT = {"cyber": "Cybersecurity", "ai": "AI", "india": "India", "tech": "Tech", "stocks": "Indian stocks",
         "economy": "Global markets", "space": "Space", "world": "World"}
_FONT_PATHS = [
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]
_BOLD_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]


def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    for path in (_FONT_PATHS if not bold else _FONT_PATHS[:1] + _BOLD_PATHS + _FONT_PATHS[1:]):
        try:
            return ImageFont.truetype(path, size, index=1 if bold and path.endswith(".ttc") else 0)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _drawable(text: str) -> str:
    """Drop emoji / joiners the font can't render (they show as empty boxes)."""
    cleaned = "".join(ch for ch in text if ord(ch) < 0x2E80 and ch != "\u200d" and not 0x2190 <= ord(ch) <= 0x2BFF)
    return cleaned.lstrip(" :-|") or text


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
        while draw.textlength(lines[-1] + "\u2026", font=font) > max_w and " " in lines[-1]:
            lines[-1] = lines[-1].rsplit(" ", 1)[0]
        lines[-1] = lines[-1].rstrip(".,;:- ") + "\u2026"
    return lines


def _story_count(digest: Digest) -> int:
    return len(digest.must_read) + sum(len(v) for v in digest.radar.values())


def render_card(digest: Digest, when: datetime, catalog: Catalog | None = None, name: str = "") -> bytes:
    title_font = _font(37, True)
    probe = ImageDraw.Draw(Image.new("RGB", (W, 10)))
    text_w = W - 2 * PAD - 92
    group_color = (lambda g: catalog.group_colors.get(g, ACCENT)) if catalog else (lambda g: ACCENT)

    # --- layout pass: must-read rows
    y = 292
    rows = []
    for n, s in enumerate(digest.must_read, 1):
        lines = _wrap(probe, _drawable(s.lead.title), title_font, text_w, 2)
        rows.append((n, s, lines, y))
        y += 47 * len(lines) + 30
    tiles_label_y = y + 22
    tiles = [(g, len(v)) for g, v in digest.radar.items() if v]
    tiles_y = tiles_label_y + 56
    tile_h, tile_gap = 78, 14
    n_rows = (len(tiles) + 1) // 2
    height = max(MIN_H, tiles_y + n_rows * (tile_h + tile_gap) + 36)

    img = Image.new("RGB", (W, height), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 10, height], fill=ACCENT)

    # --- header
    headline = f"{name}, your news for today" if name else "Your news for today"
    size = 62
    while size > 40 and d.textlength(headline, font=_font(size, True)) > W - 2 * PAD:
        size -= 2  # keep the personal headline on one line
    d.text((PAD, 52 + (62 - size) // 2), headline, font=_font(size, True), fill=TEXT)
    d.text((PAD, 128), when.strftime("%A, %d %B %Y"), font=_font(32), fill=MUTED)
    n_stories = _story_count(digest)
    pill = f"{n_stories} stories  \u00b7  about {max(round(n_stories * 0.5), 1)} min"
    pill_font = _font(30, True)
    pw = int(d.textlength(pill, font=pill_font)) + 48
    d.rounded_rectangle([PAD, 184, PAD + pw, 238], radius=27, fill=PANEL)
    d.text((PAD + 24, 192), pill, font=pill_font, fill=ACCENT)

    # --- must read
    d.rectangle([PAD, 260, PAD + 8, 290], fill=ACCENT)
    d.text((PAD + 24, 258), "MUST READ", font=_font(30, True), fill=MUTED)
    for n, story, lines, ry in rows:
        color = group_color(catalog.categories[story.lead.category].group) if catalog else ACCENT
        d.ellipse([PAD, ry + 2, PAD + 56, ry + 58], fill=color)
        num, nf = str(n), _font(32, True)
        d.text((PAD + 28 - d.textlength(num, font=nf) / 2, ry + 12), num, font=nf, fill=BG)
        urgent = URGENT.get(story.tier)
        if urgent:
            d.ellipse([PAD + 40, ry - 4, PAD + 62, ry + 18], fill=urgent, outline=BG, width=4)
        for i, line in enumerate(lines):
            d.text((PAD + 92, ry + i * 47), line, font=title_font, fill=TEXT)

    # --- the rest of the day: one tile per section
    d.rectangle([PAD, tiles_label_y - 2, PAD + 8, tiles_label_y + 28], fill=ACCENT)
    d.text((PAD + 24, tiles_label_y), "THE REST OF TODAY", font=_font(30, True), fill=MUTED)
    tile_w = (W - 2 * PAD - 20) // 2
    name_font, count_font = _font(31, True), _font(40, True)
    for i, (g, count) in enumerate(tiles):
        x = PAD + (i % 2) * (tile_w + 20)
        ty = tiles_y + (i // 2) * (tile_h + tile_gap)
        color = group_color(g)
        d.rounded_rectangle([x, ty, x + tile_w, ty + tile_h], radius=18, fill=PANEL)
        d.rounded_rectangle([x, ty, x + 10, ty + tile_h], radius=5, fill=color)
        label = SHORT.get(g) or (catalog.groups.get(g, g).title() if catalog else g)
        d.text((x + 30, ty + 22), label, font=name_font, fill=TEXT)
        c = str(count)
        d.text((x + tile_w - 28 - d.textlength(c, font=count_font), ty + 15), c, font=count_font, fill=color)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
