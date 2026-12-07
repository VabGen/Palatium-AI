"""Resolvable ``[n]`` stay for UI chips; dangling / zero-source cites are stripped."""

from __future__ import annotations

from palatium_ai.domain.content import (
    CodeBlock,
    ContentDocument,
    DocumentMeta,
    ListBlock,
    ListItem,
    ParagraphBlock,
    TableBlock,
)
from palatium_ai.domain.content.citations.markers import strip_citation_markers


def _doc(*blocks: object, refs: tuple[str, ...] = ("Обращение.docx",)) -> ContentDocument:
    return ContentDocument(
        schema_version=1,
        locale="ru-RU",
        blocks=blocks,  # type: ignore[arg-type]
        actions=(),
        meta=DocumentMeta(confidence=0.9, requires_review=False, source_refs=refs),
    )


def test_keeps_resolvable_marker_for_inline_chips() -> None:
    doc = _doc(ParagraphBlock(text="Вывод по документу[1]"))

    cleaned = strip_citation_markers(doc, source_count=len(doc.meta.source_refs))

    block = cleaned.blocks[0]
    assert isinstance(block, ParagraphBlock)
    assert "[1]" in block.text


def test_strips_dangling_marker_without_matching_source() -> None:
    """Alive: raw ``[13]`` with one source_ref is noise, not a cite chip."""
    doc = _doc(ParagraphBlock(text="Вывод[3] и ещё[13]"))

    cleaned = strip_citation_markers(doc, source_count=1)

    block = cleaned.blocks[0]
    assert isinstance(block, ParagraphBlock)
    assert "[3]" not in block.text
    assert "[13]" not in block.text
    assert "Вывод" in block.text


def test_keeps_markdown_link_that_looks_like_a_marker() -> None:
    doc = _doc(ParagraphBlock(text="подробнее [1](https://example.com/a)"))

    cleaned = strip_citation_markers(doc, source_count=1)

    block = cleaned.blocks[0]
    assert isinstance(block, ParagraphBlock)
    assert block.text == "подробнее [1](https://example.com/a)"


def test_code_block_is_verbatim() -> None:
    doc = _doc(CodeBlock(language="python", content="items = data[1]"))

    cleaned = strip_citation_markers(doc, source_count=1)

    assert cleaned.blocks == doc.blocks


def test_list_and_table_keep_resolvable_markers() -> None:
    doc = _doc(
        ListBlock(style="unordered", items=(ListItem(text="Пункт[1]"),)),
        TableBlock(columns=("A",), rows=(("ячейка[1]",),)),
    )

    cleaned = strip_citation_markers(doc, source_count=1)

    list_block = cleaned.blocks[0]
    assert isinstance(list_block, ListBlock)
    assert list_block.items[0].text == "Пункт[1]"
    table = cleaned.blocks[1]
    assert isinstance(table, TableBlock)
    assert table.rows[0][0] == "ячейка[1]"


def test_no_sources_strips_all_inline_markers() -> None:
    doc = _doc(ParagraphBlock(text="УНП — 190123456 [2]. Банк [13]."), refs=())

    cleaned = strip_citation_markers(doc, source_count=0)

    block = cleaned.blocks[0]
    assert isinstance(block, ParagraphBlock)
    assert "[2]" not in block.text
    assert "[13]" not in block.text
    assert "190123456" in block.text


def test_trailing_footnote_bibliography_is_stripped() -> None:
    """Live 2026-12-01: analysis + ``[1] П. 1.3 Договора.`` dump must lose the dump."""
    doc = _doc(
        ParagraphBlock(text="Согласование Спецификации: проверить Приложение 1."),
        ParagraphBlock(text="[1] П. 1.3 Договора."),
        ParagraphBlock(text="[2] П. 3.2 Договора."),
        ParagraphBlock(text="[6] П. 5.4 Договора."),
    )

    cleaned = strip_citation_markers(doc, source_count=0)

    assert len(cleaned.blocks) == 1
    assert isinstance(cleaned.blocks[0], ParagraphBlock)
    assert "Согласование" in cleaned.blocks[0].text
    assert "[1] П." not in cleaned.plain_text()


def test_inline_marker_after_claim_is_not_a_bibliography() -> None:
    doc = _doc(ParagraphBlock(text="Гарантийный срок: 3 месяца [1]."))

    cleaned = strip_citation_markers(doc, source_count=1)

    assert "[1]" in cleaned.plain_text()


def test_footnote_only_document_is_not_erased() -> None:
    """I7: do not replace a whole answer with emptiness when every block looks like a cite."""
    doc = _doc(
        ParagraphBlock(text="[1] П. 1.3 Договора."),
        ParagraphBlock(text="[2] П. 3.2 Договора."),
    )

    cleaned = strip_citation_markers(doc, source_count=0)
    assert len(cleaned.blocks) == 2
    assert "П. 1.3" in cleaned.plain_text()
    assert "[1]" not in cleaned.plain_text()
