"""Contract: the I1 producer measures, it does not ask the model (SPEC-001 §4-§5).

The producer's whole value is that a finding cannot exist without a verbatim anchor. These
tests pin the three ways that could silently stop being true: a paraphrase counted as a
finding, an ambiguous sentence treated as an anchor, and truncated coverage reported as full.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from palatium_ai.application.services.evidence_measure import (
    coverage_from_answer,
    findings_from_answer,
    worker_result_from_answer,
)
from palatium_ai.application.services.evidence_verifier import verify_quotes

SOURCE = (
    "Договор хранения заключается в письменной форме.\n"
    "Срок хранения в договоре не указан.\n"
    "Стороны несут ответственность за сохранность имущества."
)
ATTACHMENT = uuid4()


def test_only_verbatim_sentences_become_findings() -> None:
    answer = "Срок хранения в договоре не указан. Полагаю, что срок составляет пять лет."
    findings = findings_from_answer(answer, attachment_id=ATTACHMENT, source_text=SOURCE)

    assert [finding.claim for finding in findings] == ["Срок хранения в договоре не указан."]
    assert findings[0].evidence[0].quote == "Срок хранения в договоре не указан."
    assert findings[0].evidence[0].attachment_id == ATTACHMENT


def test_paraphrase_yields_no_findings_instead_of_a_confident_zero() -> None:
    answer = "В договоре отсутствует условие о сроке хранения."
    assert findings_from_answer(answer, attachment_id=ATTACHMENT, source_text=SOURCE) == ()


def test_ambiguity_is_not_an_anchor() -> None:
    source = "Срок 5 лет.\nСрок 5 лет."
    assert findings_from_answer("Срок 5 лет.", attachment_id=ATTACHMENT, source_text=source) == ()


def test_every_produced_finding_survives_verification_unchanged() -> None:
    """The producer and the verifier must agree by construction, or I1 measures nothing."""
    answer = "Договор хранения заключается в письменной форме."
    result = worker_result_from_answer(answer, attachment_id=ATTACHMENT, source_text=SOURCE)

    assert result.status == "success"
    assert result.coverage.findings_total == result.coverage.findings_with_evidence == 1


@pytest.mark.asyncio()
async def test_produced_findings_pass_verify_quotes() -> None:
    answer = "Срок хранения в договоре не указан. Стороны несут ответственность за сохранность имущества."
    result = worker_result_from_answer(answer, attachment_id=ATTACHMENT, source_text=SOURCE)
    report = await verify_quotes(result, {ATTACHMENT: SOURCE})

    assert report.result.status == "success"
    assert len(report.result.findings) == 2
    assert all(check.matched for check in report.checks)


def test_answer_without_citation_is_not_success() -> None:
    result = worker_result_from_answer("Кратко: условий о сроке нет.", attachment_id=ATTACHMENT, source_text=SOURCE)

    assert result.status == "no_evidence"
    assert result.missing, "I1: a refusal names what is missing"
    assert result.coverage.findings_with_evidence == 0


def test_truncated_answer_reports_partial_coverage() -> None:
    full = "\n".join(f"Пункт номер {index} договора хранения сторон." for index in range(1, 6))
    answer = "Пункт номер 1 договора хранения сторон."
    coverage = coverage_from_answer(answer, full, findings=())

    assert coverage.units_total == 5
    assert coverage.units_read == 1, "a prefix must not claim it covered the whole document"


def test_empty_document_is_measured_zero_not_unknown() -> None:
    coverage = coverage_from_answer("", "", findings=())
    assert coverage.units_total == 0
    assert coverage.units_read == 0
