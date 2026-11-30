"""Contract: what the graph may do with a worker answer (I2, SPEC-001 §4).

``decide_after_worker`` is the seam the invariant test points at, so these cases pin its
*edges*, not just its happy path: ungrounded prose, honest refusals, and the one input that
must never be treated as "no evidence" — a turn that was not measured at all.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from palatium_ai.application.orchestration.selectors import AnswerDisposition, decide_after_worker
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult


def _coverage(*, findings: int) -> Coverage:
    return Coverage(
        unit_kind="page",
        units_total=3,
        units_read=3,
        findings_total=findings,
        findings_with_evidence=findings,
        requirements_total=0,
        requirements_met=0,
    )


def _finding() -> Finding:
    return Finding(
        claim="Срок хранения не указан",
        kind="gap",
        evidence=(Evidence(attachment_id=uuid4(), page=2, quote="Срок хранения в договоре не указан."),),
    )


def _evidence_backed() -> WorkerResult:
    return WorkerResult(status="success", findings=(_finding(),), coverage=_coverage(findings=1))


def _no_evidence() -> WorkerResult:
    return WorkerResult(
        status="no_evidence",
        missing=("evidence_quotes_not_verbatim",),
        coverage=_coverage(findings=0),
    )


@pytest.mark.parametrize("grounding", ("optional", "none"))
def test_optional_grounding_may_answer_from_knowledge(grounding: str) -> None:
    assert decide_after_worker(_no_evidence(), grounding=grounding) == "answer"  # type: ignore[arg-type]


def test_required_grounding_with_evidence_answers() -> None:
    assert decide_after_worker(_evidence_backed(), grounding="required") == "answer"


def test_required_grounding_without_evidence_refuses() -> None:
    assert decide_after_worker(_no_evidence(), grounding="required") == "honest_refusal"


def test_needs_clarification_asks_instead_of_refusing() -> None:
    """The worker already knows what it lacks; a refusal would hide the question."""
    result = WorkerResult(
        status="needs_clarification",
        missing=("attachment_id",),
        coverage=_coverage(findings=0),
    )
    assert decide_after_worker(result, grounding="required") == "clarify"


def test_failure_refuses_rather_than_answering() -> None:
    result = WorkerResult(status="failure", coverage=_coverage(findings=0))
    assert decide_after_worker(result, grounding="required") == "honest_refusal"


def test_unmeasured_turn_is_not_blamed() -> None:
    """``None`` is "not measured", and I7 forbids treating it as "nothing was there"."""
    assert decide_after_worker(None, grounding="required") == "answer"


def test_partial_with_evidence_still_answers() -> None:
    """A partially covered document that does cite something is a weaker answer, not a refusal."""
    result = WorkerResult(
        status="partial",
        findings=(_finding(),),
        missing=("pages_5_10_not_read",),
        coverage=_coverage(findings=1),
    )
    assert decide_after_worker(result, grounding="required") == "answer"


def test_partial_without_evidence_refuses() -> None:
    result = WorkerResult(
        status="partial",
        missing=("pages_5_10_not_read",),
        coverage=_coverage(findings=0),
    )
    assert decide_after_worker(result, grounding="required") == "honest_refusal"


def test_the_seam_never_schedules_a_revision() -> None:
    """A retry without new evidence is the loop SPEC-001 §6 rejects; Critic owns revisions."""
    dispositions: set[AnswerDisposition] = set()
    for grounding in ("required", "optional", "none"):
        for result in (None, _no_evidence(), _evidence_backed()):
            dispositions.add(decide_after_worker(result, grounding=grounding))  # type: ignore[arg-type]
    assert "revise" not in dispositions


def test_required_grounding_never_answers_without_findings() -> None:
    """The invariant, stated as a property over every constructible status."""
    for result in (
        _no_evidence(),
        WorkerResult(status="needs_clarification", missing=("source",), coverage=_coverage(findings=0)),
        WorkerResult(status="failure", coverage=_coverage(findings=0)),
        WorkerResult(status="partial", missing=("more",), coverage=_coverage(findings=0)),
    ):
        assert decide_after_worker(result, grounding="required") != "answer"
