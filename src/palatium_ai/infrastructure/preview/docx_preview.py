# src/palatium_ai/infrastructure/preview/docx_preview.py

"""DOCX → preview blocks via python-docx (no rendering engine, no LibreOffice).

The projector walks body items **in document order** (``iter_inner_content``), so a
table between two paragraphs stays between them. It preserves emphasis as the
markdown markers the block renderer already understands, resolves list
numbering/bullets from the numbering part, and reports images as omitted instead
of dropping them silently.

Fidelity limits are explicit, not hidden: floats, text boxes, headers/footers,
comments and images are not projected.
"""

from __future__ import annotations

import re

from io import BytesIO
from typing import TYPE_CHECKING
from zipfile import BadZipFile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml.ns import qn
from docx.table import Table

from palatium_ai.domain.attachments.preview import (
    PreviewDocument,
    PreviewNote,
    PreviewProjectionError,
)
from palatium_ai.domain.content.content_document import (
    LIST_LEVEL_MAX,
    ContentBlock,
    HeadingBlock,
    HeadingLevel,
    ListBlock,
    ListItem,
    ListStyle,
    ParagraphBlock,
    TableBlock,
)
from palatium_ai.infrastructure.preview._common import (
    MAX_BLOCKS,
    MAX_CELL_CHARS,
    MAX_HEADING_CHARS,
    MAX_LIST_ITEM_CHARS,
    MAX_PARAGRAPH_CHARS,
    MAX_TABLE_COLUMNS,
    MAX_TABLE_ROWS,
    clip,
    split_long,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from docx.document import Document as DocxDocument
    from docx.text.paragraph import Paragraph

_HEADING_STYLE = re.compile(r"^Heading([1-9])$", re.IGNORECASE)
_HEADING_LEVELS: tuple[HeadingLevel, ...] = (1, 2, 3)
_BULLET_FORMATS = frozenset({"bullet", "none"})


def project_docx(data: bytes, *, filename: str) -> PreviewDocument:
    """Project the original ``.docx`` bytes into typed preview blocks."""
    _ = filename  # the rail already shows the filename as its header
    try:
        document = Document(BytesIO(data))
    except (PackageNotFoundError, BadZipFile, KeyError, ValueError, OSError) as exc:
        raise PreviewProjectionError("docx package unreadable") from exc

    builder = _DocxBlockBuilder(document)
    blocks, notes = builder.build()
    return PreviewDocument(kind="document", blocks=tuple(blocks), notes=tuple(notes))


class _DocxBlockBuilder:
    """Stateful walk over body items; keeps consecutive list items in one block."""

    def __init__(self, document: DocxDocument) -> None:
        self._document = document
        self._blocks: list[ContentBlock] = []
        self._notes: list[PreviewNote] = []
        self._list_items: list[ListItem] = []
        self._list_ordered = False
        self._full = False

    def build(self) -> tuple[list[ContentBlock], list[PreviewNote]]:
        for item in self._body_items():
            if self._full:
                self._note("blocks_truncated")
                break
            if isinstance(item, Table):
                self._flush_list()
                self._append_table(item)
            else:
                self._append_paragraph(item)
        self._flush_list()
        shapes = len(self._document.inline_shapes)
        if shapes:
            self._note("images_omitted")
        return self._blocks, self._notes

    def _body_items(self) -> list[Paragraph | Table]:
        try:
            return list(self._document.iter_inner_content())
        except AttributeError:  # python-docx < 1.1 has no ordered iterator
            return list(self._document.paragraphs)

    # ---- paragraphs ---------------------------------------------------------
    def _append_paragraph(self, paragraph: Paragraph) -> None:
        text = _paragraph_markdown(paragraph)
        if not text:
            return
        heading_level = _heading_level(paragraph)
        if heading_level is not None:
            self._flush_list()
            heading, _ = clip(text, MAX_HEADING_CHARS)
            self._push(HeadingBlock(level=heading_level, text=heading))
            return
        numbering = _numbering_state(self._document, paragraph)
        if numbering is not None:
            ordered, level = numbering
            if self._list_items and ordered != self._list_ordered:
                self._flush_list()
            self._list_ordered = ordered
            item, _ = clip(text, MAX_LIST_ITEM_CHARS)
            self._list_items.append(ListItem(text=item, level=min(level, LIST_LEVEL_MAX)))
            return
        self._flush_list()
        for chunk in split_long(text, MAX_PARAGRAPH_CHARS):
            self._push(ParagraphBlock(text=chunk))

    def _flush_list(self) -> None:
        if not self._list_items:
            return
        style: ListStyle = "ordered" if self._list_ordered else "unordered"
        self._push(ListBlock(style=style, items=tuple(self._list_items)))
        self._list_items = []
        self._list_ordered = False

    # ---- tables -------------------------------------------------------------
    def _append_table(self, table: Table) -> None:
        rows = _table_rows(table, self._note)
        if not rows:
            return
        if len(rows) == 1 or len(rows[0]) == 1:
            items = [ListItem(text=clip(" / ".join(row), MAX_LIST_ITEM_CHARS)[0]) for row in rows]
            self._push(ListBlock(style="unordered", items=tuple(items)))
            return
        width = len(rows[0])
        columns = tuple(rows[0])
        body = tuple(tuple(row[:width] + [""] * (width - len(row[:width]))) for row in rows[1:])
        self._push(TableBlock(columns=columns, rows=body))

    # ---- sink ---------------------------------------------------------------
    def _push(self, block: ContentBlock) -> None:
        if len(self._blocks) >= MAX_BLOCKS:
            self._full = True
            return
        self._blocks.append(block)

    def _note(self, note: PreviewNote) -> None:
        if note not in self._notes:
            self._notes.append(note)


def _heading_level(paragraph: Paragraph) -> HeadingLevel | None:
    style = paragraph.style
    if style is None:
        return None
    style_id = style.style_id or ""
    if style_id.lower() == "title":
        return 1
    match = _HEADING_STYLE.match(style_id)
    if match is None:
        return None
    level = min(int(match.group(1)), 3)
    return _HEADING_LEVELS[level - 1]


def _numbering_state(document: DocxDocument, paragraph: Paragraph) -> tuple[bool, int] | None:
    """``(ordered, level)`` when the paragraph is a list item, else ``None``.

    Two shapes exist in real files: direct numbering (``w:numPr`` on the paragraph,
    what Word writes since 2007) and the built-in ``List Bullet``/``List Number``
    styles. Both are lists; ignoring the style variant would flatten every
    template-generated list into paragraphs.
    """
    p_pr = paragraph._p.pPr
    num_pr = None if p_pr is None else p_pr.find(qn("w:numPr"))
    if num_pr is None:
        return _style_list_state(paragraph)
    level = _w_val_int(num_pr.find(qn("w:ilvl")))
    num_id = _w_val_int(num_pr.find(qn("w:numId")))
    fmt = _numbering_format(document, num_id, 0 if level is None else level) if num_id is not None else None
    return fmt not in _BULLET_FORMATS, 0 if level is None else level


def _w_val_int(element: object) -> int | None:
    """``w:val`` of an oxml element as an int; malformed values read as absent."""
    value = getattr(element, "get", None)
    raw = value(qn("w:val")) if value is not None else None
    try:
        return None if raw is None else int(raw)
    except TypeError, ValueError:
        return None


def _style_list_state(paragraph: Paragraph) -> tuple[bool, int] | None:
    style = paragraph.style
    style_id = "" if style is None else (style.style_id or "")
    ordered = style_id.startswith("ListNumber")
    if not ordered and not style_id.startswith("ListBullet"):
        return None
    tail = style_id[-1:]
    level = int(tail) - 1 if tail.isdigit() else 0
    return ordered, max(level, 0)


def _numbering_format(document: DocxDocument, num_id: int, level: int) -> str | None:
    """Resolve ``w:numFmt`` for one (numId, ilvl); unknown numbering reads as a bullet."""
    try:
        numbering = document.part.numbering_part.element
    except AttributeError, KeyError, NotImplementedError:
        return None
    for num in numbering.findall(qn("w:num")):
        if num.get(qn("w:numId")) != str(num_id):
            continue
        abstract_ref = num.find(qn("w:abstractNumId"))
        if abstract_ref is None:
            return None
        abstract_id = abstract_ref.get(qn("w:val"))
        for abstract in numbering.findall(qn("w:abstractNum")):
            if abstract.get(qn("w:abstractNumId")) != abstract_id:
                continue
            for lvl in abstract.findall(qn("w:lvl")):
                if lvl.get(qn("w:ilvl")) is None or int(lvl.get(qn("w:ilvl")) or 0) != level:
                    continue
                fmt = lvl.find(qn("w:numFmt"))
                return None if fmt is None else fmt.get(qn("w:val"))
    return None


def _paragraph_markdown(paragraph: Paragraph) -> str:
    """Runs → text with bold/italic markers the block renderer understands."""
    parts: list[str] = []
    for run in paragraph.runs:
        text = run.text.replace("\x0b", " ").replace("\t", " ")
        if not text:
            continue
        if text.strip():
            if run.bold and run.italic:
                text = f"***{text}***"
            elif run.bold:
                text = f"**{text}**"
            elif run.italic:
                text = f"*{text}*"
        parts.append(text)
    joined = re.sub(r"[ \t]{2,}", " ", "".join(parts)).strip()
    return joined or paragraph.text.strip()


def _table_rows(table: Table, note: Callable[[PreviewNote], None]) -> list[list[str]]:
    """Rows of clipped cell text; truncation is reported through ``note``."""
    rows: list[list[str]] = []
    for row_index, row in enumerate(table.rows):
        if row_index >= MAX_TABLE_ROWS:
            note("rows_truncated")
            break
        cells: list[str] = []
        for cell_index, cell in enumerate(row.cells):
            if cell_index >= MAX_TABLE_COLUMNS:
                note("columns_truncated")
                break
            text = " / ".join(line.strip() for line in cell.text.splitlines() if line.strip())
            value, cut = clip(text, MAX_CELL_CHARS)
            if cut:
                note("cells_truncated")
            cells.append(value)
        if any(cell.strip() for cell in cells):
            rows.append(cells)
    return rows


__all__ = ["project_docx"]
