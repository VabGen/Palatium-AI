"""The transcript projection must not delete the answer's own structure (P9 §6.1).

``plain_text`` is what the next turn, the dialog window and every acceptance
measurement read. It used to drop two things the person *does* see on screen:

* the row label of a list item — «**Поставка:** осуществляется партиями…» flattened to
  «• осуществляется партиями…», a sentence without its subject;
* the ``#`` marker of a section — a headed document flattened to a bare bullet run, which
  every structural check then judged as a fragment dump.

The tests pin both, plus the nested-row shape that must keep working.
"""

from __future__ import annotations

from palatium_ai.domain.content.content_document import (
    ContentDocument,
    DocumentMeta,
    HeadingBlock,
    KeyValueBlock,
    KeyValueItem,
    ListBlock,
    ListItem,
    ParagraphBlock,
)


def _document(*blocks: object) -> ContentDocument:
    return ContentDocument(schema_version=1, locale="ru", title=None, meta=DocumentMeta(confidence=0.8), blocks=blocks)  # type: ignore[arg-type]


def test_a_labelled_row_keeps_its_label() -> None:
    document = _document(
        ListBlock(
            type="list",
            style="unordered",
            items=(
                ListItem(text="осуществляется партиями по заявке", emphasis="Поставка"),
                ListItem(text="120 000,00 BYN", emphasis="Сумма договора"),
            ),
        )
    )
    text = document.plain_text()
    assert "Поставка: осуществляется партиями по заявке" in text
    assert "Сумма договора: 120 000,00 BYN" in text


def test_a_row_without_a_label_is_unchanged() -> None:
    document = _document(
        ListBlock(type="list", style="unordered", items=(ListItem(text="первый пункт"),)),
    )
    assert document.plain_text() == "• первый пункт"


def test_a_nested_row_keeps_both_the_indent_and_the_label() -> None:
    document = _document(
        ListBlock(
            type="list",
            style="unordered",
            items=(ListItem(text="подусловие", emphasis="4.2", level=1),),
        )
    )
    assert document.plain_text() == "  · 4.2: подусловие"


def test_a_section_keeps_its_heading_marker() -> None:
    document = _document(
        HeadingBlock(type="heading", level=2, text="Риски"),
        ParagraphBlock(type="paragraph", text="Просрочка оплаты."),
    )
    text = document.plain_text()
    assert "## Риски" in text
    assert "Просрочка оплаты." in text


def test_a_key_value_panel_flattens_to_label_lines_not_bullets() -> None:
    document = _document(
        KeyValueBlock(
            type="kv",
            items=(KeyValueItem(label="Сумма", value="120 000,00 BYN"),),
        )
    )
    assert document.plain_text() == "Сумма: 120 000,00 BYN"
