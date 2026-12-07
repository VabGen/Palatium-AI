# src/palatium_ai/infrastructure/preview/xlsx_preview.py

"""XLSX → preview blocks via openpyxl (cached values, formulas as a fallback).

Workbook previews are capped per sheet (rows/columns/cells) because the rail is a
narrow panel, not a spreadsheet grid. Two read passes are used on purpose: the
formula workbook gives the real structure (including formulas), the value workbook
gives the cached result Excel last calculated. A formula cell without a cached
value is shown as its formula text — a blank cell would be an invented "no data"
claim.
"""

from __future__ import annotations

import datetime as dt

from io import BytesIO
from typing import TYPE_CHECKING, Any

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
from palatium_ai.infrastructure.preview._common import (
    MAX_CELL_CHARS,
    MAX_HEADING_CHARS,
    MAX_LIST_ITEM_CHARS,
    MAX_SHEETS,
    MAX_TABLE_COLUMNS,
    MAX_TABLE_ROWS,
    clip,
)

if TYPE_CHECKING:
    from openpyxl import Workbook
    from openpyxl.worksheet.worksheet import Worksheet


def project_xlsx(data: bytes, *, filename: str) -> PreviewDocument:
    """Project the original ``.xlsx`` bytes into typed preview blocks."""
    _ = filename  # the rail already shows the filename as its header
    formula_book = _load(data, data_only=False)
    value_book = _load(data, data_only=True)

    notes: list[PreviewNote] = []
    blocks: list[ContentBlock] = []
    try:
        sheets = formula_book.worksheets
        if len(sheets) > MAX_SHEETS:
            notes.append("sheets_truncated")
        for sheet in sheets[:MAX_SHEETS]:
            values = value_book[sheet.title] if sheet.title in value_book.sheetnames else None
            rows = _sheet_rows(sheet, values, notes)
            if not rows:
                continue
            blocks.append(HeadingBlock(level=2, text=clip(sheet.title, MAX_HEADING_CHARS)[0]))
            blocks.extend(_sheet_blocks(rows))
    finally:
        formula_book.close()
        value_book.close()

    # An empty workbook is a real state; the rail shows its own "nothing to show"
    # line, so do not fabricate a paragraph here.
    return PreviewDocument(kind="sheet", blocks=tuple(blocks), notes=tuple(notes))


def _load(data: bytes, *, data_only: bool) -> Workbook:
    """One read pass over the workbook; the extra is imported here, not at module load.

    ``openpyxl`` ships in the ``attachments`` extra, so a core install must still be
    importable — the same lazy pattern ``document_parser`` uses for the same reason.
    """
    from zipfile import BadZipFile

    try:
        from openpyxl import load_workbook
        from openpyxl.utils.exceptions import InvalidFileException
    except ImportError as exc:  # pragma: no cover - install-dependent
        msg = "openpyxl is required to preview .xlsx; install it with `uv sync --frozen --extra attachments`"
        raise PreviewProjectionError(msg) from exc
    try:
        return load_workbook(BytesIO(data), read_only=True, data_only=data_only)
    except (BadZipFile, InvalidFileException, KeyError, ValueError, OSError, TypeError) as exc:
        raise PreviewProjectionError("xlsx workbook unreadable") from exc


def _sheet_rows(
    sheet: Worksheet,
    values: Worksheet | None,
    notes: list[PreviewNote],
) -> list[list[str]]:
    rows: list[list[str]] = []
    for row_index, row in enumerate(
        sheet.iter_rows(min_row=1, max_row=MAX_TABLE_ROWS + 1, max_col=MAX_TABLE_COLUMNS, values_only=True),
    ):
        if row_index >= MAX_TABLE_ROWS:
            notes.append("rows_truncated")
            break
        values_row = _values_row(values, row_index)
        rendered = [_cell_text(value, cached, notes) for value, cached in zip(row, values_row, strict=False)]
        if any(text.strip() for text in rendered):
            rows.append(rendered)
    return _trim_width(rows)


def _values_row(sheet: Worksheet | None, row_index: int) -> tuple[Any, ...]:
    """Cached values of one row, aligned with the formula row; empty when absent."""
    if sheet is None:
        return ()
    rows = sheet.iter_rows(
        min_row=row_index + 1,
        max_row=row_index + 1,
        max_col=MAX_TABLE_COLUMNS,
        values_only=True,
    )
    return next(iter(rows), ())


def _trim_width(rows: list[list[str]]) -> list[list[str]]:
    """Drop trailing all-empty columns (worksheet width, not data)."""
    if not rows:
        return rows
    width = max((len(row) for row in rows), default=0)
    while width > 0 and not any(row[width - 1].strip() for row in rows if len(row) >= width):
        width -= 1
    return [row[:width] + [""] * (width - len(row[:width])) for row in rows]


def _sheet_blocks(rows: list[list[str]]) -> list[ContentBlock]:
    width = max(len(row) for row in rows)
    if width == 0:
        return []
    if width == 1:
        items = [ListItem(text=clip(row[0], MAX_LIST_ITEM_CHARS)[0]) for row in rows]
        return [ListBlock(style="unordered", items=tuple(items))]
    columns = tuple(rows[0])
    if len(rows) == 1:
        # A header-only sheet: keep the values visible without duplicating them.
        return [TableBlock(columns=tuple("" for _ in columns), rows=(tuple(rows[0]),))]
    return [TableBlock(columns=columns, rows=tuple(tuple(row) for row in rows[1:]))]


def _cell_text(value: Any, cached: Any, notes: list[PreviewNote]) -> str:
    """Formula cells show the cached result; without one, the formula itself."""
    if isinstance(value, str) and value.startswith("="):
        value = cached if cached is not None else value
    if value is None:
        return ""
    if isinstance(value, dt.datetime):
        text = value.isoformat(sep=" ")
    elif isinstance(value, dt.date | dt.time):
        text = value.isoformat()
    elif isinstance(value, float) and value.is_integer():
        text = str(int(value))
    else:
        text = str(value)
    clipped, cut = clip(text, MAX_CELL_CHARS)
    if cut and "cells_truncated" not in notes:
        notes.append("cells_truncated")
    return clipped


__all__ = ["project_xlsx"]
