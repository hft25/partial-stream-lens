"""Terminal table rendering with display-width aware padding (CJK safe)."""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence


def display_width(text: str) -> int:
    """Terminal columns occupied by ``text`` (wide / fullwidth chars count 2)."""
    width = 0
    for ch in text:
        if unicodedata.combining(ch):
            continue
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width


def pad(text: str, width: int, *, align: str = "left") -> str:
    """Pad ``text`` with spaces to ``width`` display columns."""
    gap = max(0, width - display_width(text))
    if align == "right":
        return " " * gap + text
    return text + " " * gap


def render_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    *,
    aligns: Sequence[str] | None = None,
    indent: str = "",
) -> str:
    """Render a plain-text table whose columns line up in a monospace font."""
    columns = len(headers)
    if aligns is None:
        aligns = ["left"] * columns
    widths = [display_width(h) for h in headers]
    for row in rows:
        for i in range(columns):
            cell = row[i] if i < len(row) else ""
            widths[i] = max(widths[i], display_width(cell))

    def format_row(cells: Sequence[str]) -> str:
        return indent + "  ".join(
            pad(cells[i] if i < len(cells) else "", widths[i], align=aligns[i])
            for i in range(columns)
        ).rstrip()

    lines = [format_row(headers), indent + "  ".join("-" * w for w in widths)]
    lines.extend(format_row(row) for row in rows)
    return "\n".join(lines)


__all__ = ["display_width", "pad", "render_table"]
