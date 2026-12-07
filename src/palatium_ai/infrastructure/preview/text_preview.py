# src/palatium_ai/infrastructure/preview/text_preview.py

"""Plain text / Markdown / CSV → preview blocks.

Text is decoded by the same function the parser uses, so a CP1251 CSV from a
Windows export looks the same in the rail as in the model context. Markdown goes
through the deterministic ``prose_to_blocks`` parser (no LLM): headings, lists
and fences are structure, everything else is a paragraph.
"""

from __future__ import annotations

import csv
import io

from palatium_ai.domain.attachments.preview import (
    PreviewDocument,
    PreviewNote,
    PreviewProjectionError,
)
from palatium_ai.domain.content.content_document import (
    ContentBlock,
    HeadingBlock,
    ListBlock,
    ListItem,
    TableBlock,
)
from palatium_ai.domain.content.markdown_blocks import prose_to_blocks
from palatium_ai.infrastructure.parsing.document_parser import decode_text
from palatium_ai.infrastructure.preview._common import (
    MAX_BLOCKS,
    MAX_CELL_CHARS,
    MAX_LIST_ITEM_CHARS,
    MAX_TABLE_COLUMNS,
    MAX_TABLE_ROWS,
    MAX_TEXT_CHARS,
    clip,
)

_CSV_MEDIA_TYPE = "text/csv"


def project_text(data: bytes, *, mime_type: str, filename: str) -> PreviewDocument:
    """Project a text-ish upload; ``text/csv`` becomes a table, the rest prose."""
    text = decode_text(data, kind="text")
    if mime_type == _CSV_MEDIA_TYPE:
        return _project_csv(text, filename=filename)
    return _project_prose(text)


def _project_prose(text: str) -> PreviewDocument:
    notes: list[PreviewNote] = []
    if len(text) > MAX_TEXT_CHARS:
        text = _cut_at_word(text, MAX_TEXT_CHARS)
        notes.append("text_truncated")
    if not text.strip():
        return PreviewDocument(kind="text", blocks=(), notes=tuple(notes))
    title, parsed = prose_to_blocks(text)
    blocks: list[ContentBlock] = []
    if title:
        blocks.append(HeadingBlock(level=1, text=title))
    blocks.extend(parsed)
    if len(blocks) > MAX_BLOCKS:
        blocks = blocks[:MAX_BLOCKS]
        notes.append("blocks_truncated")
    return PreviewDocument(kind="text", blocks=tuple(blocks), notes=tuple(notes))


def _project_csv(text: str, *, filename: str) -> PreviewDocument:
    notes: list[PreviewNote] = []
    rows = _csv_rows(text, filename=filename, notes=notes)
    if not rows:
        return PreviewDocument(kind="sheet", blocks=(), notes=tuple(notes))
    blocks = _csv_blocks(rows)
    return PreviewDocument(kind="sheet", blocks=tuple(blocks), notes=tuple(notes))


def _csv_rows(text: str, *, filename: str, notes: list[PreviewNote]) -> list[list[str]]:
    delimiter = _sniff_delimiter(text, filename=filename)
    rows: list[list[str]] = []
    try:
        reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        for row_index, raw in enumerate(reader):
            if row_index >= MAX_TABLE_ROWS:
                notes.append("rows_truncated")
                break
            cells = [_cell(value, notes) for value in raw[:MAX_TABLE_COLUMNS]]
            if len(raw) > MAX_TABLE_COLUMNS and "columns_truncated" not in notes:
                notes.append("columns_truncated")
            if any(value.strip() for value in cells):
                rows.append(cells)
    except csv.Error as exc:
        raise PreviewProjectionError("csv unreadable") from exc
    return _normalize_width(rows)


def _sniff_delimiter(text: str, *, filename: str) -> str:
    sample = text[:4096]
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        return "\t" if filename.lower().endswith(".tsv") else ","


def _normalize_width(rows: list[list[str]]) -> list[list[str]]:
    """Pad ragged rows: ``TableBlock`` requires every row to match the header."""
    if not rows:
        return rows
    width = max(len(row) for row in rows)
    return [row + [""] * (width - len(row)) for row in rows]


def _csv_blocks(rows: list[list[str]]) -> list[ContentBlock]:
    width = len(rows[0])
    if width <= 1:
        items = [ListItem(text=clip(row[0], MAX_LIST_ITEM_CHARS)[0]) for row in rows]
        return [ListBlock(style="unordered", items=tuple(items))]
    if len(rows) == 1:
        return [TableBlock(columns=tuple("" for _ in range(width)), rows=(tuple(rows[0]),))]
    return [TableBlock(columns=tuple(rows[0]), rows=tuple(tuple(row) for row in rows[1:]))]


def _cell(value: str, notes: list[PreviewNote]) -> str:
    text, cut = clip(value.strip(), MAX_CELL_CHARS)
    if cut and "cells_truncated" not in notes:
        notes.append("cells_truncated")
    return text


def _cut_at_word(text: str, limit: int) -> str:
    cut = text[:limit].rfind(" ")
    return text[:cut] if cut > limit // 2 else text[:limit]


__all__ = ["project_text"]
