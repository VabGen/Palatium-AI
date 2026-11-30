"""Golden: a file with text is never reported as empty, and an empty one is never reported as read.

Why this file exists (SPEC-001 §8). Two traces from the 2026-11 audit are the case law here:

1. ``findings_count=0 status=success confidence=1.0`` — a worker pointing at nothing while
   claiming success. I1 makes that record unconstructible, and the producer makes the count real.
2. "В файле нет текста / файл пуст" said about a document whose text we had in hand. I7 allows
   that wording only when the measurement says ``units_total == 0``.

The documents are synthetic: the real uploads contain personal data and are not committed, so
each case below reproduces the *shape* of the trace with a contract body of the same kind
(clauses, numbers, several pages). Nothing here calls a model — these are arithmetic assertions
over the measured record, which is why they can run in CI on every push.
"""

from __future__ import annotations

from uuid import uuid4

from palatium_ai.application.services.evidence_measure import (
    coverage_from_answer,
    worker_result_from_claims,
)
from palatium_ai.domain.agents.evidence import CoverageWeights

WEIGHTS = CoverageWeights(evidence=0.5, coverage=0.3, requirements=0.2)

CONTRACT = (
    "[[page 1]]\n"
    "ДОГОВОР ХРАНЕНИЯ № 15/2026\n"
    "Хранитель обязуется принять имущество и возвратить его в сохранности.\n"
    "[[page 2]]\n"
    "Срок хранения в договоре не указан.\n"
    "Стороны несут ответственность за сохранность имущества."
)


def test_a_document_with_text_produces_findings_not_a_refusal() -> None:
    """Trace 2: the answer was replaced by "файл пуст" while the text was right there."""
    result = worker_result_from_claims(
        [
            ("Срок хранения не согласован", "Срок хранения в договоре не указан."),
            ("Ответственность возложена на стороны", "Стороны несут ответственность за сохранность имущества."),
        ],
        answer="Срок хранения в договоре не указан. Стороны несут ответственность за сохранность имущества.",
        attachment_id=uuid4(),
        source_text=CONTRACT,
    )

    assert result.status == "success"
    assert result.missing == (), "a non-empty file gives us nothing to refuse"
    assert len(result.findings) == 2
    # Page markers are navigation, not content: 4 real lines, not 6 units with two uncitable ones.
    assert result.coverage.units_total == 4
    assert result.coverage.units_read == 2


def test_a_precise_quotation_scores_a_perfect_evidence_term() -> None:
    result = worker_result_from_claims(
        [("Срок хранения не согласован", "Срок хранения в договоре не указан.")],
        answer="Срок хранения в договоре не указан.",
        attachment_id=uuid4(),
        source_text=CONTRACT,
    )
    assert result.coverage.findings_total == 1
    assert result.coverage.findings_with_evidence == 1
    assert result.coverage.findings_with_evidence / result.coverage.findings_total == 1.0


def test_a_paraphrase_is_reported_honestly_instead_of_confidently() -> None:
    """Trace 1: the failure mode was a confident zero — 1.0 over an empty finding list."""
    result = worker_result_from_claims(
        [("Договор бессрочный", "договор заключается бессрочно")],
        answer="Договор хранения бессрочный.",
        attachment_id=uuid4(),
        source_text=CONTRACT,
    )

    assert result.status == "no_evidence"
    assert result.coverage.findings_with_evidence == 0
    assert result.coverage.findings_total == 1
    assert result.coverage.confidence(WEIGHTS) < 1.0


def test_measured_empty_document_is_the_only_case_where_zero_coverage_is_the_truth() -> None:
    """``units_total == 0`` is a measurement, not an assumption — and it is not renormalised."""
    coverage = coverage_from_answer("В документе нет текста.", "", findings=(), unit_kind="page")

    assert coverage.units_total == 0
    assert coverage.units_read == 0
    assert coverage.findings_total == 0
    assert coverage.confidence(WEIGHTS) == 0.0
