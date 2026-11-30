"""Contract: ``verify_quotes`` is the I3 gate (SPEC-001 §4, §8).

The invariant test asks "does a bad quote get dropped". This module pins the decisions around
it: which *reason* is reported, what happens to a finding with several quotes, and how the
surviving set is recounted into ``Coverage``. Those details are what make the metric auditable
after the fact — a single "dropped" counter cannot tell an invented quote from an ambiguous one.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from palatium_ai.application.services.evidence_verifier import (
    MISSING_QUOTES_NOT_VERBATIM,
    classify_quote,
    normalize_for_match,
    verify_quotes,
)
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult

SOURCE = "Штраф за просрочку составляет 10 процентов за каждый день просрочки."


def _coverage(*, findings: int, with_evidence: int | None = None) -> Coverage:
    return Coverage(
        unit_kind="page",
        units_total=1,
        units_read=1,
        findings_total=findings,
        findings_with_evidence=findings if with_evidence is None else with_evidence,
        requirements_total=0,
        requirements_met=0,
    )


def _finding(attachment_id: object, *quotes: str) -> Finding:
    return Finding(
        claim="Штраф за просрочку",
        kind="fact",
        evidence=tuple(Evidence(attachment_id=attachment_id, page=1, quote=q) for q in quotes),  # type: ignore[arg-type]
    )


def _result(*findings: Finding, status: str = "success") -> WorkerResult:
    return WorkerResult(
        status=status,  # type: ignore[arg-type]
        findings=findings,
        coverage=_coverage(findings=len(findings)),
    )


def test_normalisation_folds_case_and_yo_but_nothing_else() -> None:
    assert normalize_for_match("  ШТРАФ \n за  просрочку ") == normalize_for_match("штраф за просрочку")
    assert normalize_for_match("Ёлка") == normalize_for_match("елка")
    # Punctuation and word forms are evidence, not noise: only case/ё/whitespace are folded.
    assert normalize_for_match("штраф,") != normalize_for_match("штраф")
    assert normalize_for_match("просрочка") != normalize_for_match("просрочки")


def test_non_breaking_space_normalises_like_a_space() -> None:
    assert normalize_for_match("10\u00a0процентов") == normalize_for_match("10 процентов")


def test_quote_seen_twice_is_ambiguous_not_evidence() -> None:
    text = "Срок 5 лет. Повтор: срок 5 лет."
    assert classify_quote("срок 5 лет", text) == "ambiguous_quote"


def test_quote_absent_is_reported_as_not_found() -> None:
    assert classify_quote("штраф десять процентов", SOURCE) == "quote_not_found"


def test_missing_attachment_is_a_distinct_reason() -> None:
    assert classify_quote("штраф", None) == "attachment_not_provided"


@pytest.mark.asyncio()
async def test_a_finding_with_one_invented_quote_is_dropped_whole() -> None:
    """One real quote does not launder one fabricated one — the claim is only half supported."""
    attachment_id = uuid4()
    finding = _finding(attachment_id, "штраф за просрочку составляет 10 процентов", "штраф 10% в день")
    report = await verify_quotes(_result(finding), {attachment_id: SOURCE})

    assert report.result.findings == ()
    assert [check.matched for check in report.checks] == [True, False]
    assert report.result.status == "no_evidence"


@pytest.mark.asyncio()
async def test_partial_loss_keeps_success_and_recounts_coverage() -> None:
    attachment_id = uuid4()
    good = _finding(attachment_id, "штраф за просрочку")
    bad = _finding(attachment_id, "пеня сто рублей в сутки")
    report = await verify_quotes(_result(good, bad), {attachment_id: SOURCE})

    assert report.result.status == "success"
    assert report.result.findings == (good,)
    assert report.checks[0].finding_index == 0
    assert report.checks[1].finding_index == 1
    assert report.result.coverage.findings_total == 2
    assert report.result.coverage.findings_with_evidence == 1
    # The fixture has no requirement list (requirements_total=0), so that axis is excluded and
    # the surviving weights renormalise over 0.8: (0.5*0.5 + 0.3*1) / 0.8 = 0.6875 (SPEC-001 §4.1).
    assert report.result.coverage.confidence(_weights()) == pytest.approx(0.6875)


def _weights() -> object:
    from palatium_ai.domain.agents.evidence import CoverageWeights

    return CoverageWeights(evidence=0.5, coverage=0.3, requirements=0.2)


@pytest.mark.asyncio()
async def test_losing_every_quote_names_what_is_missing() -> None:
    attachment_id = uuid4()
    report = await verify_quotes(_result(_finding(attachment_id, "пеня сто рублей")), {attachment_id: SOURCE})

    assert report.result.status == "no_evidence"
    assert report.result.missing == (MISSING_QUOTES_NOT_VERBATIM,)


@pytest.mark.asyncio()
async def test_partial_results_are_not_escalated_into_a_refusal() -> None:
    """``partial`` already commits to nothing; dropping its quotes must not invent a refusal."""
    attachment_id = uuid4()
    report = await verify_quotes(_result(_finding(attachment_id, "пеня сто рублей"), status="partial"), {attachment_id: SOURCE})

    assert report.result.status == "partial"
    assert report.result.missing == ()


@pytest.mark.asyncio()
async def test_worker_coverage_is_overwritten_by_the_measurement() -> None:
    """A worker claiming 1 of 1 evidenced findings cannot survive a recount (I12)."""
    attachment_id = uuid4()
    worker_claim = WorkerResult(
        status="success",
        findings=(_finding(attachment_id, "пеня сто рублей"),),
        coverage=_coverage(findings=1, with_evidence=1),
    )
    report = await verify_quotes(worker_claim, {attachment_id: SOURCE})

    assert report.result.coverage.findings_total == 1
    assert report.result.coverage.findings_with_evidence == 0


@pytest.mark.asyncio()
async def test_no_findings_at_all_is_a_no_op() -> None:
    report = await verify_quotes(_result(status="failure"), {})
    assert report.result.status == "failure"
    assert report.checks == ()
    assert report.dropped == 0
