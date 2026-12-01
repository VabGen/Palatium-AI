# src/palatium_ai/application/agents/formatter/document_markdown.py

"""Project a validated ``ContentDocument`` back to formatter GFM (F2).

The locale repair used to send ``document.plain_text()`` and ask the model to "rewrite
Markdown": a table became a run of ``a | b`` lines, a key-value panel became
``Label: value`` — structure the reparsed answer could no longer carry. This module is
the inverse of ``markdown_parser`` for the block vocabulary the Formatter emits, so a
repair round-trip keeps the typed blocks instead of melting them into prose.

It is a *projection*, not a writer: every string comes from the document it receives,
nothing is re-worded (I11). Blocks that GFM cannot express are projected onto the
closest lossless-data form and named in the docstring below — never dropped silently.
"""

from __future__ import annotations

from palatium_ai.domain.content.content_document import (
    CalloutBlock,
    ChartBlock,
    CodeBlock,
    ContentBlock,
    ContentDocument,
    DividerBlock,
    FormulaBlock,
    HeadingBlock,
    IconToken,
    KeyValueBlock,
    ListBlock,
    ParagraphBlock,
    StepsBlock,
    TableBlock,
    WidgetBlock,
)

#: Callout tone → Alert marker understood by ``markdown_parser._CALLOUT_START``.
_CALLOUT_MARKER: dict[str, str] = {
    "info": "NOTE",
    "success": "SUCCESS",
    "warning": "WARNING",
    "danger": "DANGER",
}


def document_to_markdown(document: ContentDocument) -> str:
    """Render the document as the GFM its own parser reads back.

    ``actions`` are deliberately not emitted: they are turn-scoped HITL gates minted
    by the server, not prose, and re-emitting tags would ask the parser to mint a
    second set. ``chart`` has no GFM block, so it is projected as a table with the same
    labels/series values (the chart type is lost, the data is not); a ``widget`` is an
    opaque ref, so only its title/kind and href survive as text.
    """
    parts: list[str] = []
    if document.title:
        parts.append(f"# {document.title}")
    for block in document.blocks:
        rendered = _block_markdown(block)
        if rendered:
            parts.append(rendered)
    return "\n\n".join(parts)


def _block_markdown(block: ContentBlock) -> str:
    match block:
        case HeadingBlock() | ParagraphBlock():
            return _prose_markdown(block)
        case ListBlock() | TableBlock() | KeyValueBlock() | StepsBlock():
            return _structured_markdown(block)
        case _:
            return _rich_markdown(block)


def _prose_markdown(block: HeadingBlock | ParagraphBlock) -> str:
    if isinstance(block, HeadingBlock):
        return f"{'#' * block.level} {_icon_prefix(block.icon)}{block.text}"
    return f"{_icon_prefix(block.icon)}{block.text}"


def _structured_markdown(block: ListBlock | TableBlock | KeyValueBlock | StepsBlock) -> str:
    match block:
        case ListBlock():
            return _list_markdown(block)
        case TableBlock():
            return _table_markdown(block.columns, block.rows)
        case KeyValueBlock():
            return _kv_markdown(block)
        case StepsBlock():
            return "\n".join(f"{index}. **{item.title}:** {item.body}" for index, item in enumerate(block.items, start=1))


def _rich_markdown(block: ContentBlock) -> str:
    match block:
        case CalloutBlock():
            return _callout_markdown(block)
        case CodeBlock():
            info = f"{block.language}:{block.filename}" if block.filename else block.language
            return f"```{info}\n{block.content}\n```"
        case FormulaBlock():
            return f"$${block.latex}$$"
        case ChartBlock():
            return _chart_markdown(block)
        case DividerBlock():
            return "---"
        case WidgetBlock():
            label = block.title or block.kind
            return f"{label}: {block.href}" if block.href else label
        case _:
            # ContentBlock is a closed union; an unknown member cannot be projected.
            return ""


def _list_markdown(block: ListBlock) -> str:
    lines: list[str] = []
    for index, item in enumerate(block.items, start=1):
        marker = f"{index}." if block.style == "ordered" else "-"
        emphasis = f"**{item.emphasis}:** " if item.emphasis else ""
        lines.append(f"{'  ' * item.level}{marker} {_icon_prefix(item.icon)}{emphasis}{item.text}")
    return "\n".join(lines)


def _table_markdown(columns: tuple[str, ...], rows: tuple[tuple[str, ...], ...]) -> str:
    header = "| " + " | ".join(_cell(column) for column in columns) + " |"
    separator = "| " + " | ".join("---" for _ in columns) + " |"
    body = ["| " + " | ".join(_cell(cell) for cell in row) + " |" for row in rows]
    return "\n".join([header, separator, *body])


def _callout_markdown(block: CalloutBlock) -> str:
    marker = _CALLOUT_MARKER.get(block.tone, "NOTE")
    title = f" {block.title}" if block.title else ""
    body_lines = (f"{_icon_prefix(block.icon)}{block.body}").splitlines() or [""]
    quoted = "\n".join(f"> {line}" for line in body_lines)
    return f"> [!{marker}]{title}\n{quoted}"


def _kv_markdown(block: KeyValueBlock) -> str:
    return "\n".join(f"- **{item.label}:** {item.value}" for item in block.items)


def _chart_markdown(block: ChartBlock) -> str:
    columns: tuple[str, ...] = ("", *(series.name for series in block.series))
    rows = tuple((label, *(f"{series.values[index]:g}" for series in block.series)) for index, label in enumerate(block.labels))
    table = _table_markdown(columns, rows)
    if not block.title:
        return table
    return f"**{block.title}**\n\n{table}"


def _icon_prefix(icon: IconToken | None) -> str:
    """Leading ``<icon/>`` — the parser pulls it back into the typed ``icon`` field."""
    return f'<icon name="{icon}"/> ' if icon else ""


def _cell(value: str) -> str:
    """One table cell: a pipe must not split the row, a newline must not end it."""
    return value.replace("|", "\\|").replace("\n", " ").strip()


__all__ = ["document_to_markdown"]
