# src/palatium_ai/domain/content/compare_columns.py

"""Label comparison-table side columns with real upload basenames (pure, no I/O).

The model invents «Черновик (draft)» / «Файл (docx)» / «Файл A» — users cannot tell
which upload is which. When the turn already declared filenames in ``source_refs``,
side columns become those basenames. Attribute column (index 0) is unchanged.
"""

from __future__ import annotations

from collections.abc import Sequence

from palatium_ai.domain.content.content_document import ContentBlock, ContentDocument, TableBlock

__all__ = ["apply_compare_column_filenames", "label_compare_side_columns"]


def label_compare_side_columns(
    columns: tuple[str, ...],
    *,
    filenames: Sequence[str],
) -> tuple[str, ...]:
    """Rewrite side headers to ``filenames`` when widths match (1 attribute + N files)."""
    names = tuple(name.strip() for name in filenames if (name or "").strip())
    if len(names) < 2:
        return columns
    if len(columns) != len(names) + 1:
        return columns
    attr = (columns[0] or "").strip() or columns[0]
    return (attr, *names)


def apply_compare_column_filenames(
    document: ContentDocument,
    *,
    filenames: Sequence[str],
) -> ContentDocument:
    """Rewrite every matching ``table`` block; no-op when nothing changes."""
    names = tuple(name.strip() for name in filenames if (name or "").strip())
    if len(names) < 2:
        return document
    changed = False
    new_blocks: list[ContentBlock] = []
    for block in document.blocks:
        if isinstance(block, TableBlock):
            labeled = label_compare_side_columns(block.columns, filenames=names)
            if labeled != block.columns:
                changed = True
                new_blocks.append(block.model_copy(update={"columns": labeled}))
                continue
        new_blocks.append(block)
    if not changed:
        return document
    return document.model_copy(update={"blocks": tuple(new_blocks)})
