# scripts/_sse_result_plain.py
"""Shared SSE ``event: result`` → plain text for HTTP smokes/diags.

Live frames nest the formatter envelope under ``result.output``
(``{task_id, result: {output: ContentDocument, …}}``). Runners that only read
top-level ``document`` / heading ``text`` report ``final_chars=0`` or drop list
rows — keep one flattener so every smoke sees the same surface.
"""

from __future__ import annotations


def block_plain_lines(block: dict[str, object]) -> list[str]:
    """Flatten one ContentDocument block (heading/paragraph/list/table/…) to lines."""
    parts: list[str] = []
    text = block.get("text")
    if isinstance(text, str) and text.strip():
        parts.append(text.strip())
    body = block.get("body")
    if isinstance(body, str) and body.strip():
        parts.append(body.strip())
    content = block.get("content")
    if isinstance(content, str) and content.strip():
        parts.append(content.strip())
    items = block.get("items")
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            item_text = item.get("text")
            if isinstance(item_text, str) and item_text.strip():
                parts.append(item_text.strip())
                continue
            title = item.get("title")
            item_body = item.get("body")
            label = item.get("label")
            value = item.get("value")
            if isinstance(title, str) and title.strip():
                if isinstance(item_body, str) and item_body.strip():
                    parts.append(f"{title.strip()} — {item_body.strip()}")
                else:
                    parts.append(title.strip())
            elif isinstance(label, str) and isinstance(value, str):
                parts.append(f"{label.strip()}: {value.strip()}")
            elif isinstance(item_body, str) and item_body.strip():
                parts.append(item_body.strip())
    columns = block.get("columns")
    rows = block.get("rows")
    if isinstance(columns, list) and columns:
        parts.append(" | ".join(str(c) for c in columns))
    if isinstance(rows, list):
        parts.extend(" | ".join(str(cell) for cell in row) for row in rows if isinstance(row, list))
    return parts


def plain_from_document(document: dict[str, object]) -> str:
    """Flatten a ContentDocument dict (title + all block kinds)."""
    parts: list[str] = []
    title = document.get("title")
    if isinstance(title, str) and title.strip():
        parts.append(title.strip())
    blocks = document.get("blocks")
    if isinstance(blocks, list):
        for block in blocks:
            if isinstance(block, dict):
                parts.extend(block_plain_lines(block))
    return "\n".join(parts).strip()


def plain_from_envelope(envelope: dict[str, object]) -> str:
    """FormatterTaskResult-shaped envelope: prefer ``output``, else bare document."""
    output = envelope.get("output")
    if isinstance(output, dict):
        plain = plain_from_document(output)
        if plain:
            return plain
    if isinstance(envelope.get("blocks"), list):
        return plain_from_document(envelope)
    return ""


def plain_from_result_payload(payload: dict[str, object]) -> str:
    """Top-level SSE ``event: result`` payload (may nest ``result`` / ``document``)."""
    nested = payload.get("result")
    if isinstance(nested, dict):
        plain = plain_from_envelope(nested)
        if plain:
            return plain
        for key in ("text", "answer", "content"):
            value = nested.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    document = payload.get("document")
    if isinstance(document, dict):
        plain = plain_from_document(document)
        if plain:
            return plain
    plain = plain_from_envelope(payload)
    if plain:
        return plain
    for key in ("text", "answer", "content"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


__all__ = [
    "block_plain_lines",
    "plain_from_document",
    "plain_from_envelope",
    "plain_from_result_payload",
]
