# src/palatium_ai/infrastructure/preview/_common.py

"""Shared caps and text helpers for preview projections.

Caps exist because a preview is rendered inside a side rail, not a document
viewer: a 50 000-row workbook or a 2 MB paragraph would freeze the pane. Every
cap is reported as a :data:`~palatium_ai.domain.attachments.preview.PreviewNote`
so an incomplete projection never looks complete.
"""

from __future__ import annotations

MAX_HEADING_CHARS = 500
MAX_PARAGRAPH_CHARS = 8_000
MAX_LIST_ITEM_CHARS = 2_000
MAX_CELL_CHARS = 200
MAX_TABLE_COLUMNS = 20
MAX_TABLE_ROWS = 200
MAX_SHEETS = 5
MAX_BLOCKS = 300
MAX_TEXT_CHARS = 60_000

ELLIPSIS = "…"


def clip(text: str, limit: int) -> tuple[str, bool]:
    """Cut ``text`` to ``limit`` chars; the boolean says the value was cut."""
    if len(text) <= limit:
        return text, False
    if limit <= len(ELLIPSIS):
        return text[:limit], True
    return text[: limit - len(ELLIPSIS)].rstrip() + ELLIPSIS, True


def split_long(text: str, limit: int) -> list[str]:
    """Split a long line at whitespace so no paragraph exceeds the block cap."""
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    rest = text
    while len(rest) > limit:
        cut = rest.rfind(" ", 0, limit)
        if cut <= limit // 2:
            cut = limit
        parts.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    if rest:
        parts.append(rest)
    return parts


__all__ = [
    "ELLIPSIS",
    "MAX_BLOCKS",
    "MAX_CELL_CHARS",
    "MAX_HEADING_CHARS",
    "MAX_LIST_ITEM_CHARS",
    "MAX_PARAGRAPH_CHARS",
    "MAX_SHEETS",
    "MAX_TABLE_COLUMNS",
    "MAX_TABLE_ROWS",
    "MAX_TEXT_CHARS",
    "clip",
    "split_long",
]
