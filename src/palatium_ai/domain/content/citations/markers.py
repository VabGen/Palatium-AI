# src/palatium_ai/domain/content/citations/markers.py

"""Inline ``[n]`` markers for UI cite chips — strip what the user cannot resolve.

Resolvable markers (``1..source_count``) stay so BlockRenderer can paint chips next
to the claim. Dangling markers and cites with *zero* declared sources are stripped:
raw ``[2]`` / ``[13]`` over an empty or mismatched ``source_refs`` is noise, not
grounding (alive UX 2026-12-04). Markdown links ``[1](url)`` are never cites.

A trailing *bibliography* of ``[n] П. …`` lines is also stripped (live 2026-12-01).
"""

from __future__ import annotations

import re

from palatium_ai.domain.content.content_document import (
    ContentBlock,
    ContentDocument,
    ListBlock,
    ListItem,
    ParagraphBlock,
    TableBlock,
)

#: ``[12]`` not followed by ``(`` — a markdown link ``[1](url)`` is a real control.
_MARKER_RE = re.compile(r"\[(\d{1,2})\](?!\()")
#: One whole block that is only a citation-shaped footnote line (``[1] П. 1.3 …``).
_FOOTNOTE_LINE = re.compile(r"^\s*\[\d{1,2}\]\s+\S")
#: Split a paragraph that packed several footnote lines into one block.
_LINE_SPLIT = re.compile(r"\r?\n+")

__all__ = ["CITATION_MARKER_RE", "strip_citation_markers", "strip_orphan_footnote_appendix"]

#: Re-export for clients that want the same pattern as the server.
CITATION_MARKER_RE = _MARKER_RE


def strip_citation_markers(document: ContentDocument, *, source_count: int) -> ContentDocument:
    """Drop unresolvable ``[n]``; keep resolvable cites for chips; strip footnote dump.

    Footnote appendix runs *before* dangling-marker strip: ``[1] П. 1.3…`` must still
    look like a bibliography line when we decide to cut it (I7 / live 2026-12-01).
    """
    cleaned = strip_orphan_footnote_appendix(document)
    return _strip_unresolvable_markers(cleaned, source_count=max(0, int(source_count)))


def strip_orphan_footnote_appendix(document: ContentDocument) -> ContentDocument:
    """Drop a trailing run of ``[n] …`` bibliography blocks; keep inline markers.

    Structural only (055): a block is a footnote when *every* non-empty line matches
    the citation-shaped pattern. A claim that ends with ``[1]`` stays; a list of
    ``[1] П. 1.3 Договора.`` under the answer is filing, not a claim.
    """
    blocks = list(document.blocks)
    if not blocks:
        return document
    cut = len(blocks)
    while cut > 0 and _is_footnote_only_block(blocks[cut - 1]):
        cut -= 1
    if cut == len(blocks):
        return document
    # Never erase the whole answer: if every block was a fake bibliography, keep the
    # document as-is and let review/lint own the defect (I7).
    if cut == 0:
        return document
    return document.model_copy(update={"blocks": tuple(blocks[:cut])})


def _strip_unresolvable_markers(document: ContentDocument, *, source_count: int) -> ContentDocument:
    """Remove ``[n]`` outside ``1..source_count`` (and all cites when count is 0)."""
    changed = False
    new_blocks: list[ContentBlock] = []
    for block in document.blocks:
        rewritten = _rewrite_block_markers(block, source_count=source_count)
        if rewritten is not block:
            changed = True
        new_blocks.append(rewritten)
    if not changed:
        return document
    return document.model_copy(update={"blocks": tuple(new_blocks)})


def _rewrite_block_markers(block: ContentBlock, *, source_count: int) -> ContentBlock:
    if isinstance(block, ParagraphBlock):
        text = _strip_markers_in_text(block.text, source_count=source_count)
        return block if text == block.text else block.model_copy(update={"text": text})
    if isinstance(block, ListBlock):
        items: list[ListItem] = []
        item_changed = False
        for item in block.items:
            text = _strip_markers_in_text(item.text, source_count=source_count)
            if text != item.text:
                item_changed = True
                items.append(item.model_copy(update={"text": text}))
            else:
                items.append(item)
        return block if not item_changed else block.model_copy(update={"items": tuple(items)})
    if isinstance(block, TableBlock):
        rows: list[tuple[str, ...]] = []
        row_changed = False
        for row in block.rows:
            cells = tuple(_strip_markers_in_text(cell, source_count=source_count) for cell in row)
            if cells != row:
                row_changed = True
            rows.append(cells)
        cols = tuple(_strip_markers_in_text(col, source_count=source_count) for col in block.columns)
        col_changed = cols != block.columns
        if not row_changed and not col_changed:
            return block
        return block.model_copy(update={"columns": cols, "rows": tuple(rows)})
    return block


def _strip_markers_in_text(text: str, *, source_count: int) -> str:
    if not text or "[" not in text:
        return text

    def _replace(match: re.Match[str]) -> str:
        number = int(match.group(1))
        if source_count <= 0:
            return ""
        if 1 <= number <= source_count:
            return match.group(0)
        return ""

    return _MARKER_RE.sub(_replace, text)


def _is_footnote_only_block(block: ContentBlock) -> bool:
    if isinstance(block, ParagraphBlock):
        return _is_footnote_only_text(block.text)
    if isinstance(block, ListBlock):
        items = tuple(item for item in block.items if (item.text or "").strip())
        return bool(items) and all(_is_footnote_only_text(item.text) for item in items)
    return False


def _is_footnote_only_text(text: str) -> bool:
    lines = [line.strip() for line in _LINE_SPLIT.split(text or "") if line.strip()]
    return bool(lines) and all(_FOOTNOTE_LINE.match(line) is not None for line in lines)
