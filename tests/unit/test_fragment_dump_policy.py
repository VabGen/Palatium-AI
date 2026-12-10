"""A fragment dump is never the published answer (P9 §6.1, owner rule 2026-12-10).

The defect: a worker/Formatter answer that is only a flat run of short rows reaches the
person as excerpts («• осуществляется партиями…»), not as an answer to the question. The
policy may reorganise the model's strings but never author new ones, and a turn that asked
for the file body verbatim is exempt — there the fragments *are* the deliverable.

Each repair is pinned separately, so a future change that folds every list into a
paragraph (and loses the metadata-panel shape) fails instead of passing quietly.
"""

from __future__ import annotations

import pytest

from palatium_ai.domain.content.content_document import (
    ContentDocument,
    DocumentMeta,
    HeadingBlock,
    KeyValueBlock,
    ListBlock,
    ListItem,
    ParagraphBlock,
    TableBlock,
)
from palatium_ai.domain.policies.fragment_dump import FragmentDumpPolicy


def _document(*blocks: object, title: str | None = None) -> ContentDocument:
    return ContentDocument(schema_version=1, locale="ru", title=title, meta=DocumentMeta(confidence=0.8), blocks=blocks)  # type: ignore[arg-type]


def _rows(*items: ListItem) -> ListBlock:
    return ListBlock(type="list", style="unordered", items=tuple(items))


def _dump(*texts: str) -> ContentDocument:
    return _document(_rows(*(ListItem(text=text) for text in texts)))


DUMP_TEXTS = (
    "осуществляется партиями по заявке в течение 5 рабочих дней",
    "производится в течение 20 банковских дней с даты приёмки",
    "начисляется 0,15% за каждый день просрочки оплаты",
    "120 000,00 BYN",
    "до 31 декабря 2026 года",
)


def test_a_flat_run_of_short_rows_is_a_dump() -> None:
    assert FragmentDumpPolicy.dump_rows(_dump(*DUMP_TEXTS)) == len(DUMP_TEXTS)


def test_three_rows_are_a_list_not_a_dump() -> None:
    assert FragmentDumpPolicy.dump_rows(_dump(*DUMP_TEXTS[:3])) == 0


def test_a_headed_document_is_never_a_dump() -> None:
    document = _document(
        HeadingBlock(type="heading", level=2, text="Условия договора"),
        _rows(*(ListItem(text=text) for text in DUMP_TEXTS)),
    )
    assert FragmentDumpPolicy.dump_rows(document) == 0


def test_a_body_paragraph_does_not_exempt_the_run_without_a_section() -> None:
    document = _document(
        ParagraphBlock(type="paragraph", text="Д" * 200),
        _rows(*(ListItem(text=text) for text in DUMP_TEXTS)),
    )
    assert FragmentDumpPolicy.dump_rows(document) == len(DUMP_TEXTS)


def test_a_colon_lead_after_an_intro_becomes_the_section() -> None:
    document = _document(
        ParagraphBlock(type="paragraph", text="Д" * 200),
        ParagraphBlock(type="paragraph", text="Как это работает:"),
        _rows(*(ListItem(text=text) for text in DUMP_TEXTS)),
    )
    repair = FragmentDumpPolicy.apply(document, quote_requested=False)
    assert repair is not None
    assert repair.kind == "heading"
    headings = [block for block in repair.document.blocks if isinstance(block, HeadingBlock)]
    assert [heading.text for heading in headings] == ["Как это работает"]


def test_a_quote_request_keeps_the_fragments() -> None:
    assert FragmentDumpPolicy.apply(_dump(*DUMP_TEXTS), quote_requested=True) is None


def test_label_value_rows_become_a_metadata_panel() -> None:
    document = _document(
        _rows(
            ListItem(text="заявке в течение 5 рабочих дней", emphasis="Поставка"),
            ListItem(text="20 банковских дней с даты приёмки", emphasis="Оплата"),
            ListItem(text="0,15% за каждый день просрочки", emphasis="Пеня"),
            ListItem(text="120 000,00 BYN", emphasis="Сумма договора"),
        )
    )
    repair = FragmentDumpPolicy.apply(document, quote_requested=False)
    assert repair is not None
    assert repair.kind == "kv"
    assert any(isinstance(block, KeyValueBlock) for block in repair.document.blocks)
    # The panel carries the model's own words, not a summary of them.
    panel = next(block for block in repair.document.blocks if isinstance(block, KeyValueBlock))
    assert panel.items[0].label == "Поставка"
    assert panel.items[0].value == "заявке в течение 5 рабочих дней"


def test_a_lead_line_ending_with_a_colon_becomes_the_section() -> None:
    document = _document(
        ParagraphBlock(type="paragraph", text="Главные условия этого договора:"),
        _rows(*(ListItem(text=text) for text in DUMP_TEXTS)),
    )
    repair = FragmentDumpPolicy.apply(document, quote_requested=False)
    assert repair is not None
    assert repair.kind == "heading"
    headed = repair.document.blocks[0]
    assert isinstance(headed, HeadingBlock)
    assert headed.text == "Главные условия этого договора"


def test_the_documents_own_title_becomes_the_section() -> None:
    document = _document(_rows(*(ListItem(text=text) for text in DUMP_TEXTS)), title="Условия поставки")
    repair = FragmentDumpPolicy.apply(document, quote_requested=False)
    assert repair is not None
    assert repair.kind == "heading"
    assert repair.document.title is None
    first = repair.document.blocks[0]
    assert isinstance(first, HeadingBlock)
    assert first.text == "Условия поставки"


def test_without_a_label_or_a_title_the_rows_are_folded_into_one_paragraph() -> None:
    repair = FragmentDumpPolicy.apply(_dump(*DUMP_TEXTS), quote_requested=False)
    assert repair is not None
    assert repair.kind == "paragraph"
    assert repair.document.blocks
    assert all(isinstance(block, ParagraphBlock) for block in repair.document.blocks)
    text = repair.document.plain_text()
    for row in DUMP_TEXTS:
        assert row in text
    assert "•" not in text


def test_a_repaired_document_is_not_repaired_again() -> None:
    first = FragmentDumpPolicy.apply(_dump(*DUMP_TEXTS), quote_requested=False)
    assert first is not None
    assert FragmentDumpPolicy.apply(first.document, quote_requested=False) is None


def test_a_requested_list_keeps_its_bullets_and_gets_a_section() -> None:
    document = _document(
        ParagraphBlock(type="paragraph", text="Условия договора поставки структурированы в список."),
        _rows(
            ListItem(text="осуществляется партиями по заявке", emphasis="Поставка"),
            ListItem(text="20 банковских дней с даты приёмки", emphasis="Оплата"),
            ListItem(text="0,15% за каждый день просрочки", emphasis="Пеня"),
            ListItem(text="120 000,00 BYN", emphasis="Сумма договора"),
        ),
    )
    repair = FragmentDumpPolicy.apply(document, quote_requested=False, list_requested=True)
    assert repair is not None
    assert repair.kind == "heading"
    assert any(isinstance(block, ListBlock) for block in repair.document.blocks)
    assert not any(isinstance(block, KeyValueBlock) for block in repair.document.blocks)


def test_a_document_without_a_lead_still_gets_a_section_from_its_title() -> None:
    document = _document(_rows(*(ListItem(text=text) for text in DUMP_TEXTS)), title="Условия")
    repair = FragmentDumpPolicy.apply(document, quote_requested=False, list_requested=True)
    assert repair is not None
    assert repair.kind == "heading"
    assert any(isinstance(block, ListBlock) for block in repair.document.blocks)


def test_a_table_answer_is_left_alone() -> None:
    document = _document(
        TableBlock(type="table", columns=("Срок", "Сумма"), rows=(("11 мес", "5000"),)),
        _rows(*(ListItem(text=text) for text in DUMP_TEXTS)),
    )
    assert FragmentDumpPolicy.apply(document, quote_requested=False) is None


@pytest.mark.parametrize("text", ("x" * 120,))
def test_a_long_row_is_prose_not_a_fragment(text: str) -> None:
    document = _dump(text, *DUMP_TEXTS[:3])
    assert FragmentDumpPolicy.dump_rows(document) == 0


def _titled_analysis(*titles: str) -> ContentDocument:
    body = ParagraphBlock(type="paragraph", text="Поставка передаёт товар, аренда — временное пользование.")
    blocks: list[object] = []
    for title in titles:
        blocks.append(ParagraphBlock(type="paragraph", text=title))
        blocks.append(body)
    return _document(*blocks)


@pytest.mark.parametrize(
    "titles",
    (("1. Предмет договора", "**2. Правовое последствие**", "3. Цель использования", "• Оплата"),),
)
def test_section_titles_written_as_rows_become_headings(titles: tuple[str, ...]) -> None:
    """d60: the model wrote section titles as rows; the transcript must keep the sections."""
    document = _titled_analysis(*titles)
    repair = FragmentDumpPolicy.apply(document, quote_requested=False)
    assert repair is not None
    assert repair.kind == "heading"
    headings = [block.text for block in repair.document.blocks if isinstance(block, HeadingBlock)]
    assert headings == ["Предмет договора", "Правовое последствие", "Цель использования", "Оплата"]
    text = repair.document.plain_text()
    assert "## " in text
    assert "• Оплата" not in text


def test_a_trailing_row_without_a_body_is_not_a_heading() -> None:
    """A bullet that closes the answer is a list row, not a section the body belongs to."""
    document = _document(
        ParagraphBlock(type="paragraph", text="1. Предмет договора"),
        ParagraphBlock(type="paragraph", text="Тело раздела о предмете."),
        ParagraphBlock(type="paragraph", text="• Оплата"),
    )
    repair = FragmentDumpPolicy.apply(document, quote_requested=False)
    assert repair is None


def test_body_text_that_starts_with_a_digit_is_not_a_heading() -> None:
    document = _document(
        ParagraphBlock(type="paragraph", text="120 000,00 BYN — сумма договора."),
        ParagraphBlock(type="paragraph", text="Тело раздела о сумме."),
        _rows(*(ListItem(text=text) for text in DUMP_TEXTS)),
    )
    repair = FragmentDumpPolicy.apply(document, quote_requested=False)
    assert repair is None or repair.kind != "heading"


_CATALOGUE_CASES = {
    "five_documents": (
        "Договор поставки ДП-12/2026 с ООО «Гамма»",
        "Договор аренды АР-66/2026 с ООО «Дельта»",
        "Заявление на отпуск сотрудника Петрова",
        "Служебная записка о командировке в Минск",
        "Акт приёмки партии товара от 3 февраля",
    ),
    "roles": (
        "Поставщик — ООО «Гамма», УНП 300000333",
        "Покупатель — ООО «Дельта», УНП 400000444",
        "Руководитель отдела продаж Иванов Пётр",
        "Юрист по договорной работе Смирнова Анна",
    ),
    "instruction": (
        "Откройте карточку документа в СЭД",
        "Нажмите «Создать проект ответа»",
        "Укажите адресата и тему письма",
        "Приложите скан подписанного заявления",
    ),
}


@pytest.mark.parametrize("case", tuple(_CATALOGUE_CASES))
def test_an_authored_catalogue_is_a_list_not_a_dump(case: str) -> None:
    """Owner control 2a: five documents / roles / instruction steps stay bullets."""
    document = _dump(*_CATALOGUE_CASES[case])
    assert FragmentDumpPolicy.dump_rows(document) == 0
    assert FragmentDumpPolicy.apply(document, quote_requested=False) is None


def test_a_requested_requisites_panel_keeps_its_rows() -> None:
    """A panel the person asked for is the artifact: neither folded nor headed."""
    document = _document(
        _rows(
            ListItem(text="120 000,00 BYN", emphasis="Сумма"),
            ListItem(text="до 31 декабря 2026 года", emphasis="Срок"),
            ListItem(text="партиями по заявке Покупателя", emphasis="Поставка"),
            ListItem(text="в течение 20 банковских дней", emphasis="Оплата"),
        )
    )
    assert FragmentDumpPolicy.apply(document, quote_requested=False, list_requested=True) is None


def test_an_unrequested_requisites_run_becomes_a_panel_not_a_heading() -> None:
    """Without the ask, label/value rows are a metadata panel — never invented sections."""
    document = _document(
        _rows(
            ListItem(text="120 000,00 BYN", emphasis="Сумма"),
            ListItem(text="до 31 декабря 2026 года", emphasis="Срок"),
            ListItem(text="партиями по заявке Покупателя", emphasis="Поставка"),
            ListItem(text="в течение 20 банковских дней", emphasis="Оплата"),
        )
    )
    repair = FragmentDumpPolicy.apply(document, quote_requested=False)
    assert repair is not None
    assert repair.kind == "kv"
    assert not any(isinstance(block, HeadingBlock) for block in repair.document.blocks)
    text = repair.document.plain_text()
    for word in ("120 000,00 BYN", "до 31 декабря 2026 года", "партиями по заявке Покупателя"):
        assert word in text


def test_one_fragment_row_in_the_run_keeps_the_dump_verdict() -> None:
    """A catalogue with an excerpt mixed in is still an excerpt run."""
    document = _document(
        _rows(
            ListItem(text="Договор поставки ДП-12/2026 с ООО «Гамма»"),
            ListItem(text="Договор аренды АР-66/2026 с ООО «Дельта»"),
            ListItem(text="осуществляется партиями по заявке в течение 5 рабочих дней"),
            ListItem(text="120 000,00 BYN"),
        )
    )
    assert FragmentDumpPolicy.dump_rows(document) == 4
