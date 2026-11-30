"""Contract: ``Coverage.confidence`` is arithmetic, not a self-report (SPEC-001 §4, §7-§8).

Every number here is computed from measured counts. The point of the module is that the
same inputs always produce the same output: no model call, no clock, no randomness. That is
what makes ``confidence`` auditable after the fact.

Four denominator rules are pinned, one per test group (SPEC-001 §4):

===================  ==============================================  =============
measured fact        rule                                            value
===================  ==============================================  =============
findings_total == 0  lawful zero (early return)                      0.0
units_total == 0     measured empty document (early return)          0.0
units_total is None  coverage axis excluded, weight released        renormalised
requirements_total==0 requirements axis excluded, weight released   renormalised
===================  ==============================================  =============

The renormalisation is the whole point of the two exclusions: «0 of 0» is not a failure, and
a zero weight would otherwise punish an answer for data nobody collected.
"""

from __future__ import annotations

from uuid import UUID

import pytest

from pydantic import ValidationError

from palatium_ai.domain.agents.evidence import (
    TEMPLATE_CONFIDENCE,
    Coverage,
    CoverageWeights,
    Evidence,
    Finding,
    WorkerResult,
    answer_confidence,
)

#: Baseline weights from SPEC-001 §7 (``policy.yaml`` in production, SPEC-004).
WEIGHTS = CoverageWeights(evidence=0.5, coverage=0.3, requirements=0.2)


def _coverage(
    *,
    units_total: int | None,
    units_read: int = 0,
    findings_total: int = 0,
    findings_with_evidence: int = 0,
    requirements_total: int = 0,
    requirements_met: int = 0,
) -> Coverage:
    return Coverage(
        unit_kind="page",
        units_total=units_total,
        units_read=units_read,
        findings_total=findings_total,
        findings_with_evidence=findings_with_evidence,
        requirements_total=requirements_total,
        requirements_met=requirements_met,
    )


def test_spec_worked_example_is_0_8() -> None:
    """4 of 4 pages, 4 of 5 findings evidenced, 1 of 2 requirements met."""
    coverage = _coverage(
        units_total=4,
        units_read=4,
        findings_total=5,
        findings_with_evidence=4,
        requirements_total=2,
        requirements_met=1,
    )
    assert coverage.confidence(WEIGHTS) == pytest.approx(0.8)


def test_perfect_coverage_is_one() -> None:
    coverage = _coverage(
        units_total=4,
        units_read=4,
        findings_total=3,
        findings_with_evidence=3,
        requirements_total=2,
        requirements_met=2,
    )
    assert coverage.confidence(WEIGHTS) == pytest.approx(1.0)


# ── rule 1: findings_total == 0 is the lawful zero ──────────────────────────────────────


def test_zero_findings_is_the_lawful_zero_even_with_full_coverage() -> None:
    """``findings_total == 0`` ⇒ 0.0, regardless of how much was read (owner rule, SPEC-001 §6).

    Coverage is not a claim: a turn that read every page and confirmed no finding has
    nothing to be confident *about*. The terminal writer used to publish this case as
    ``0.0`` by literal; the zero now comes from this rule.
    """
    no_findings = _coverage(units_total=10, units_read=10, findings_total=0, findings_with_evidence=0)

    # Without the early return: 0.5*0 + 0.3*1 + 0.2*1 = 0.5 — half a confidence for zero evidence.
    assert no_findings.confidence(WEIGHTS) == pytest.approx(0.0)


def test_the_rejected_narrower_rule_would_pay_half_for_zero_evidence() -> None:
    """SPEC-001 §6 records the counterexample this test recomputes.

    The rejected variant was «0.0 only when findings_total == 0 **and** requirements_total ==
    0», which leaves the remaining axes free to speak. Here nothing was proven, the document
    was fully read and every requirement was ticked: the formula pays 0.5 — and
    ``requirements_met`` is a number the payload controls, i.e. an I1 bypass.
    """
    rejected = _coverage(
        units_total=10,
        units_read=10,
        findings_total=0,
        findings_with_evidence=0,
        requirements_total=2,
        requirements_met=2,
    )
    evidence_term = 0.0
    coverage_term = 10 / 10
    requirements_term = 2 / 2
    would_pay = WEIGHTS.evidence * evidence_term + WEIGHTS.coverage * coverage_term + WEIGHTS.requirements * requirements_term

    assert would_pay == pytest.approx(0.5), "the counterexample in the spec, recomputed"
    assert rejected.confidence(WEIGHTS) == pytest.approx(0.0), "the shipped rule pays nothing"


# ── rule 2: units_total == 0 is a measured empty document ───────────────────────────────


def test_measured_empty_document_is_zero_not_renormalised() -> None:
    """``units_total == 0`` is a measured empty document, so no axis may certify it.

    Evidence and requirements are pinned at their maximum on purpose: without the early
    return the answer would score 0.5*1 + 0.3*0 + 0.2*1 = 0.7 — a confident report about a
    document that contained no text to verify.
    """
    measured_empty = _coverage(
        units_total=0,
        units_read=0,
        findings_total=1,
        findings_with_evidence=1,
        requirements_total=1,
        requirements_met=1,
    )

    assert measured_empty.confidence(WEIGHTS) == pytest.approx(0.0)


# ── rule 3: unknown size excludes the coverage axis ─────────────────────────────────────


def test_unknown_size_releases_the_coverage_weight() -> None:
    """``None`` means the reader could not measure the size; that term carries no information.

    With weights (0.5, 0.2, 0.3) and a measured requirement (1 of 2) the surviving axes are
    evidence and requirements: ``(0.5*1 + 0.3*0.5) / 0.8 = 0.8125``.
    """
    weights = CoverageWeights(evidence=0.5, coverage=0.2, requirements=0.3)
    coverage = _coverage(
        units_total=None,
        findings_total=1,
        findings_with_evidence=1,
        requirements_total=2,
        requirements_met=1,
    )

    assert coverage.confidence(weights) == pytest.approx(0.8125)


def test_unknown_size_with_nothing_measured_is_zero() -> None:
    assert _coverage(units_total=None).confidence(WEIGHTS) == pytest.approx(0.0)


# ── rule 4: requirements_total == 0 excludes the requirements axis ──────────────────────


def test_a_document_without_requirements_does_not_lose_the_requirements_weight() -> None:
    """«0 of 0 requirements met» must not be read as a failure (SPEC-001 §4).

    Old behaviour: the term was ``0/1 = 0`` and kept its weight, so a flawless answer lost
    0.2 for a requirement list nobody supplied (0.8). Now the axis is excluded and the
    surviving weights renormalise over 0.8 — a clean answer is 1.0.
    """
    clean = _coverage(units_total=4, units_read=4, findings_total=2, findings_with_evidence=2, requirements_total=0)

    assert clean.confidence(WEIGHTS) == pytest.approx(1.0)


def test_a_clean_compliance_result_is_a_positive_finding_and_scores_one() -> None:
    """«Нарушений не выявлено» is a ``fact``/``gap`` finding with a quote, not an empty list.

    An empty list cannot distinguish "checked and clean" from "never looked" — that is why
    ``WorkerResult`` refuses ``success`` without findings and why this result is 1.0 while
    the empty one is 0.0.
    """
    checked = Finding(
        claim="Нарушений не выявлено: проверены разделы 1–4 договора",
        kind="gap",
        evidence=(
            Evidence(
                attachment_id=UUID("11111111-1111-1111-1111-111111111111"),
                page=1,
                quote="Разделы 1–4 настоящего договора проверены, нарушений не выявлено.",
            ),
        ),
    )
    result = WorkerResult(
        status="success",
        findings=(checked,),
        coverage=_coverage(
            units_total=4,
            units_read=4,
            findings_total=1,
            findings_with_evidence=1,
            requirements_total=0,
        ),
    )

    assert result.status == "success"
    assert result.coverage.confidence(WEIGHTS) == pytest.approx(1.0)


def test_an_empty_findings_list_cannot_express_a_negative_result() -> None:
    """The structural half of the same rule: ``success`` with no findings is not constructible."""
    with pytest.raises(ValidationError, match="I1"):
        WorkerResult(
            status="success",
            findings=(),
            coverage=_coverage(units_total=4, units_read=4, findings_total=0, requirements_total=0),
        )


# ── the remaining edges ─────────────────────────────────────────────────────────────────


def test_answer_confidence_owns_the_no_measurement_zero() -> None:
    """A turn with no worker result has proven nothing: 0.0 comes from the domain, not a call site."""
    assert answer_confidence(None, WEIGHTS) == 0.0
    measured = _coverage(units_total=4, units_read=3, findings_total=1, findings_with_evidence=1)
    # requirements_total=0 excludes that axis: (0.5*1 + 0.3*0.75) / 0.8 = 0.90625 → round 4.
    assert answer_confidence(measured, WEIGHTS) == pytest.approx(0.9062)
    assert TEMPLATE_CONFIDENCE == 1.0


def test_a_weights_row_that_only_measures_coverage_cannot_invent_a_number() -> None:
    """All weight on an axis we could not measure: 0.0 is the honest answer (no ZeroDivision)."""
    weights = CoverageWeights(evidence=0.0, coverage=1.0, requirements=0.0)
    assert _coverage(units_total=None, findings_total=1, findings_with_evidence=1).confidence(weights) == pytest.approx(0.0)


def test_confidence_is_deterministic_and_bounded() -> None:
    coverage = _coverage(
        units_total=7,
        units_read=3,
        findings_total=5,
        findings_with_evidence=2,
        requirements_total=3,
        requirements_met=1,
    )
    values = {coverage.confidence(WEIGHTS) for _ in range(5)}
    assert len(values) == 1, "same measurements must always score the same"
    only = values.pop()
    assert 0.0 <= only <= 1.0


def test_weights_are_frozen_and_closed() -> None:
    with pytest.raises(ValidationError):
        WEIGHTS.evidence = 0.9  # type: ignore[misc]
