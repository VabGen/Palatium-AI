"""Contract: ``WorkerResult`` / ``Finding`` / ``Evidence`` / ``Coverage`` (SPEC-001 §4, §8).

These are the shape guarantees the graph relies on. Unlike ``tests/invariants`` (which asks
"does the invariant hold?") this module enumerates the edge cases the models must *refuse*:
a valid-looking payload that slips through here becomes a wrong answer for the user.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from pydantic import ValidationError

from palatium_ai.domain.agents.evidence import Coverage, CoverageWeights, Evidence, Finding, WorkerResult

WEIGHTS = CoverageWeights(evidence=0.5, coverage=0.3, requirements=0.2)


def _coverage(**overrides: object) -> Coverage:
    payload: dict[str, object] = {
        "unit_kind": "page",
        "units_total": 2,
        "units_read": 2,
        "findings_total": 1,
        "findings_with_evidence": 1,
        "requirements_total": 0,
        "requirements_met": 0,
    }
    payload.update(overrides)
    return Coverage(**payload)  # type: ignore[arg-type]


def _evidence(**overrides: object) -> Evidence:
    payload: dict[str, object] = {"attachment_id": uuid4(), "page": 1, "quote": "срок хранения не указан"}
    payload.update(overrides)
    return Evidence(**payload)  # type: ignore[arg-type]


def _finding(**overrides: object) -> Finding:
    payload: dict[str, object] = {"claim": "Срок хранения не указан", "kind": "gap", "evidence": (_evidence(),)}
    payload.update(overrides)
    return Finding(**payload)  # type: ignore[arg-type]


@pytest.mark.parametrize("status", ("success", "partial", "no_evidence", "needs_clarification", "failure"))
def test_every_status_is_constructible_with_its_own_obligations(status: str) -> None:
    missing = ("attachment",) if status in {"no_evidence", "needs_clarification"} else ()
    findings = (_finding(),) if status == "success" else ()
    result = WorkerResult(status=status, findings=findings, missing=missing, coverage=_coverage())  # type: ignore[arg-type]
    assert result.status == status


def test_success_without_findings_is_not_constructible() -> None:
    with pytest.raises(ValidationError, match="I1"):
        WorkerResult(status="success", findings=(), coverage=_coverage())


@pytest.mark.parametrize("status", ("no_evidence", "needs_clarification"))
def test_refusal_without_missing_is_not_constructible(status: str) -> None:
    with pytest.raises(ValidationError, match="missing"):
        WorkerResult(status=status, findings=(), coverage=_coverage())  # type: ignore[arg-type]


def test_failure_may_be_silent_about_missing_but_must_be_recorded() -> None:
    """``failure`` is an operational fact, not a refusal: it does not owe ``missing[]``."""
    assert WorkerResult(status="failure", coverage=_coverage()).missing == ()


def test_finding_without_evidence_is_rejected() -> None:
    with pytest.raises(ValidationError):
        _finding(evidence=())


def test_evidence_quote_has_a_lower_bound_that_keeps_short_norms() -> None:
    assert _evidence(quote="запрещено").quote == "запрещено", "9 chars: a legitimate short norm"
    with pytest.raises(ValidationError):
        _evidence(quote="нельзя!")


def test_evidence_anchor_is_a_real_page_number() -> None:
    with pytest.raises(ValidationError):
        _evidence(page=0)


def test_models_reject_unknown_fields() -> None:
    """An LLM adding ``confidence`` to its payload must not be silently ignored (I9/§5)."""
    with pytest.raises(ValidationError):
        WorkerResult(status="failure", coverage=_coverage(), confidence=0.99)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        _finding(confidence=0.99)


def test_models_are_frozen() -> None:
    finding = _finding()
    with pytest.raises(ValidationError):
        finding.claim = "другое"  # type: ignore[misc]


@pytest.mark.parametrize(
    "overrides",
    (
        {"units_read": 3, "units_total": 2},
        {"findings_with_evidence": 2, "findings_total": 1},
        {"requirements_met": 2, "requirements_total": 1},
    ),
    ids=("read-more-than-total", "evidence-more-than-findings", "met-more-than-total"),
)
def test_coverage_rejects_impossible_measurements(overrides: dict[str, int]) -> None:
    with pytest.raises(ValidationError):
        _coverage(**overrides)


def test_unit_kind_has_no_default() -> None:
    """A default would silently interpret sheets as pages and report a metric nobody can read."""
    with pytest.raises(ValidationError):
        Coverage(
            units_total=1, units_read=1, findings_total=0, findings_with_evidence=0, requirements_total=0, requirements_met=0
        )  # type: ignore[call-arg]


def test_weights_must_sum_to_one() -> None:
    with pytest.raises(ValidationError):
        CoverageWeights(evidence=0.5, coverage=0.5, requirements=0.5)
