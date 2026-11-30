"""Telegram-HTML briefing template.

Design rules: typography over emoji. One accent bar per section heading, a coloured dot only on
urgent items (tier 1/2), short <code> chips for *why* an item matters, quote blocks for summaries.
Layout = header -> MUST READ -> one block per section -> collapsed "also noted".
"""

import html
import re
from collections import Counter
from datetime import datetime

from curated_news.catalog import Catalog
from curated_news.deliver.telegram import MAX_LEN
from curated_news.ranking.select import Digest, Story

SAFE_LEN = MAX_LEN - 250
BAR = "\u258c"  # left half block: a text glyph, not an emoji
DOTS = {1: "\U0001F534 ", 2: "\U0001F7E0 "}  # red/orange only; calmer items get none
_WS = re.compile(r"\s+")


def esc(text: str) -> str:
    return html.escape(text, quote=False)


def _dot(story: Story) -> str:
    return DOTS.get(story.tier, "")


def _ago(story: Story, now: datetime) -> str:
    hours = max((now - story.lead.published_at).total_seconds() / 3600, 0)
    if hours < 1:
        return f"{max(int(hours * 60), 1)}m"
    return f"{int(hours)}h" if hours < 48 else f"{int(hours // 24)}d"


def _clip(text: str, limit: int) -> str:
    text = _WS.sub(" ", text).strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(".,;:- ") + "\u2026"


def _link(story: Story, limit: int | None = None, bold: bool = False) -> str:
    title = esc(_clip(story.lead.title, limit) if limit else story.lead.title)
    inner = f"<b>{title}</b>" if bold else title
    return f'<a href="{html.escape(story.lead.url, quote=True)}">{inner}</a>'


def _chips(story: Story, n: int = 2) -> str:
    return " ".join(f"<code>{esc(r.upper())}</code>" for r in story.reasons[:n])


def _useful_summary(story: Story, limit: int) -> str:
    """RSS description, only if it adds something beyond the title."""
    s = re.sub(r"\s*(\[\W*\]|\.\.\.)\s*$|\s*The post .{0,200}$", "", story.lead.summary).strip()
    if len(s) < 40 or s.upper().startswith(("CVE ID", "ARTICLE URL")) or "Comments URL:" in s:
        return ""  # raw CVE dumps / HN link templates aren't summaries
    t = set(re.findall(r"[a-z0-9]+", story.lead.title.lower()))
    sw = set(re.findall(r"[a-z0-9]+", s.lower()))
    if t and len(t & sw) / len(t) > 0.85 and len(sw) < len(t) * 1.6:  # basically the title again
        return ""
    return _clip(s, limit)


def _byline(story: Story, now: datetime) -> str:
    extra = len(story.sources) - 1
    src = esc(story.sources[0]) + (f" +{extra}" if extra else "")
    return f"<i>{src} \u00b7 {_ago(story, now)}</i>"


def _heading(label: str) -> str:
    return f"<b>{BAR} {esc(label)}</b>"


def _focus_line(digest: Digest) -> str:
    counts: Counter = Counter()
    for s, _, _ in digest.shown():
        if s.reasons:
            counts[s.reasons[0]] += 1
    return " \u00b7 ".join(f"{esc(r)} \u00d7{n}" if n > 1 else esc(r) for r, n in counts.most_common(3))


# ---------------------------------------------------------------- items
def _must_item(i: int, s: Story, now: datetime) -> str:
    lines = [f"<b>{i + 1}</b>  {_dot(s)}{_link(s, bold=True)}"]
    if s.reasons:
        lines.append(_chips(s))
    summary = _useful_summary(s, 200)
    if summary:
        lines.append(f"<blockquote>{esc(summary)}</blockquote>")
    lines.append(_byline(s, now))
    return "\n".join(lines)


def _section_item(s: Story, now: datetime, lead: bool) -> str:
    lines = [f"{_dot(s)}{_link(s, 120, bold=lead)}"]
    summary = _useful_summary(s, 150) if lead else ""
    if summary:
        lines.append(f"<blockquote>{esc(summary)}</blockquote>")
    chips = f"{_chips(s, 1)} " if s.reasons else ""
    lines.append(f"{chips}{_byline(s, now)}")
    return "\n".join(lines)


def _split_block(heading: str, items: list[str]) -> list[str]:
    """Pack items under a heading into <= SAFE_LEN chunks; repeat heading on overflow."""
    chunks, current = [], heading
    for item in items:
        if len(current) + 2 + len(item) > SAFE_LEN and current != heading:
            chunks.append(current)
            current = f"{heading} <i>(cont.)</i>"
        current = f"{current}\n\n{item}"
    chunks.append(current)
    return chunks


def compose_digest(
    digest: Digest, catalog: Catalog, when: datetime, now: datetime | None = None, app_hint: bool = False
) -> list[str]:
    now = now or when
    stamp = when.strftime("%a %d %b %Y \u00b7 %H:%M IST")
    shown = list(digest.shown())
    if not shown:
        return [f"<b>CURATED NEWS</b>\n<i>{stamp}</i>\n\n"
                f"Nothing met the quality bar today ({digest.scanned_articles} articles scanned). Quiet day."]

    n_stories = len(shown)
    header = ["<b>CURATED NEWS</b>", f"<i>{stamp}</i>", ""]
    if digest.scanned_articles:
        header.append(f"{digest.scanned_articles} articles \u2192 <b>{n_stories} stories</b> worth your time")
    focus = _focus_line(digest)
    if focus:
        header.append(f"<i>In focus: {focus}</i>")
    head_text = "\n".join(header)

    blocks: list[list[str]] = []
    if digest.must_read:
        items = [_must_item(i, s, now) for i, s in enumerate(digest.must_read)]
        first = _split_block(_heading("MUST READ"), items)
        first[0] = f"{head_text}\n\n{first[0]}"
        blocks.append(first)
    else:
        blocks.append([head_text])

    for group_id, stories in digest.radar.items():
        label = catalog.groups.get(group_id, "MORE")
        items = [_section_item(s, now, lead=(i == 0)) for i, s in enumerate(stories)]
        blocks.append(_split_block(_heading(label), items))

    if digest.also:
        lines = [f"\u2022 {_link(s, 90)} \u2014 <i>{esc(s.sources[0])}</i>" for s in digest.also]
        blocks.append([f"{_heading('ALSO NOTED')} <i>(tap to expand)</i>\n"
                       f"<blockquote expandable>{chr(10).join(lines)}</blockquote>"])

    if app_hint:
        blocks.append(["<i>Full briefing with every section: tap the button below.</i>"])

    messages: list[str] = []
    for block in blocks:
        for chunk in block:
            if messages and len(messages[-1]) + 2 + len(chunk) <= SAFE_LEN:
                messages[-1] = f"{messages[-1]}\n\n{chunk}"
            else:
                messages.append(chunk)
    return messages
