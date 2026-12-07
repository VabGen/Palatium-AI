"""P7 — the read limit is *measured*, not counted from the answer's paragraphs.

The owner's rule for the coverage line (2026-12-06): numbers only when the unit is a real
page produced by the parser's pagination, and only for a partial read. This module pins the
measurement side of that rule — where ``N`` and ``M`` physically come from:

* a paginated body is measured at its ``[[page N]]`` markers (the parser's addressing), so
  ``M`` is the last page the parser emitted and ``N`` is how many of those pages the answer
  actually rests on;
* a docx body has no pages, so it never produces page numbers — its unit stays paragraphs
  and the renderer paints a sentence instead of a ratio;
* a full read paints no line at all.

A body without markers keeps ``units_total is None``: no measured pagination ⇒ no ratio.
"""

from __future__ import annotations

from uuid import UUID

from palatium_ai.application.agents.formatter.coverage_lines import coverage_read_line
from palatium_ai.application.services.evidence_measure import (
    coverage_from_answer,
    worker_result_from_sources,
)
from palatium_ai.domain.agents.evidence import Coverage

_ATTACHMENT = UUID("11111111-2222-3333-4444-555555555555")

_PAGINATED = (
    "[[page 1]]\nДоговор поставки заключён между сторонами.\n\n"
    "[[page 2]]\nПоставщик передаёт товар покупателю.\n\n"
    "[[page 3]]\nОплата производится в течение пяти дней.\n\n"
    "[[page 4]]\nСпоры рассматривает арбитражный суд.\n"
)

_DOCX = (
    "Договор поставки заключён между сторонами.\n"
    "Поставщик передаёт товар покупателю.\n"
    "Оплата производится в течение пяти дней.\n"
    "Споры рассматривает арбитражный суд.\n"
)


def test_pages_come_from_the_parser_addressing_not_paragraphs() -> None:
    """Two quoted pages of a four-page body: N=2, M=4 — measured, not counted."""
    coverage = coverage_from_answer(
        "Договор поставки заключён между сторонами. Оплата производится в течение пяти дней.",
        _PAGINATED,
        findings=(),
        unit_kind="page",
    )

    assert coverage.unit_kind == "page"
    assert coverage.units_total == 4
    assert coverage.units_read == 2
    assert coverage_read_line(coverage, locale="ru-RU", read_complete=False) == "Прочитано: 2 из 4 страниц."


def test_a_paginated_body_never_reports_paragraph_counts() -> None:
    """Guard: paragraphs and pages are different axes, even over the same body.

    Two sentences per page: the paragraph axis sees 8 units, the page axis sees 4. A
    paragraph count dressed as a page count is the P7 defect.
    """
    body = (
        "[[page 1]]\nДоговор поставки заключён. Стороны согласовали срок.\n\n"
        "[[page 2]]\nПоставщик передаёт товар. Покупатель принимает его.\n\n"
        "[[page 3]]\nОплата производится в срок. Споры решает суд.\n\n"
        "[[page 4]]\nДоговор вступает в силу. Приложения к нему обязательны.\n"
    )
    answer = "Договор поставки заключён. Поставщик передаёт товар."

    paragraphs = coverage_from_answer(answer, body, findings=(), unit_kind="paragraph")
    pages = coverage_from_answer(answer, body, findings=(), unit_kind="page")

    assert (pages.units_total, pages.units_read) == (4, 2)
    assert (paragraphs.units_total, paragraphs.units_read) == (8, 2)
    assert paragraphs.unit_kind == "paragraph"


def test_a_full_paginated_read_prints_nothing() -> None:
    answer = " ".join(_PAGINATED.replace("[[page ", "").split())
    measured = worker_result_from_sources(
        answer=answer,
        attachment_id=_ATTACHMENT,
        source_text=_PAGINATED,
        user_text="что в договоре?",
        unit_kind="page",
        read_complete=True,
    )

    assert measured.read_complete is True
    assert coverage_read_line(measured.coverage, locale="ru-RU", read_complete=measured.read_complete) == ""


def test_a_docx_partial_read_is_a_sentence_without_numbers() -> None:
    """A docx has no pages: the line says «часть документа» and carries no digit."""
    measured = worker_result_from_sources(
        answer="Оплата производится в течение пяти дней.",
        attachment_id=_ATTACHMENT,
        source_text=_DOCX,
        user_text="что в договоре про оплату?",
        unit_kind="paragraph",
        chunks_inspected=1,
        read_complete=False,
    )

    line = coverage_read_line(measured.coverage, locale="ru-RU", read_complete=measured.read_complete)
    assert line == "Просмотрена часть документа."
    assert not any(char.isdigit() for char in line)


def test_a_paginated_body_without_markers_has_no_ratio() -> None:
    """No markers ⇒ no measured pagination ⇒ ``units_total is None`` ⇒ no denominator."""
    coverage = coverage_from_answer("тело без разметки страниц", "тело без разметки страниц", findings=(), unit_kind="page")

    assert coverage.units_total is None
    assert coverage_read_line(coverage, locale="ru-RU", read_complete=False) == "Просмотрена часть документа."


def test_the_measurement_is_serialisable_on_the_worker_result() -> None:
    """The renderer reads the fact from the record, not from a nearby local."""
    measured = worker_result_from_sources(
        answer="Оплата производится в течение пяти дней.",
        attachment_id=_ATTACHMENT,
        source_text=_DOCX,
        user_text="какие условия оплаты?",
        unit_kind="paragraph",
        chunks_inspected=2,
        read_complete=False,
    )

    assert measured.read_complete is False
    restored = type(measured).model_validate_json(measured.model_dump_json())
    assert restored.read_complete is False
    assert restored.coverage.unit_kind == "paragraph"


def test_the_default_is_silence_not_a_guess() -> None:
    """A caller that never states completeness gets no line — the fail-closed default."""
    coverage = Coverage(
        unit_kind="paragraph",
        units_total=10,
        units_read=3,
        findings_total=1,
        findings_with_evidence=1,
        requirements_total=0,
        requirements_met=0,
    )

    assert coverage_read_line(coverage, locale="ru-RU") == ""
