"""I2 — ``grounding="required"`` never answers without evidence.

Spec: ``docs/specs/SPEC-001.md`` §4 (worker result) + ``SPEC-004.md`` §4 (policy).

The disposition seam is ``decide_after_worker``: ``grounding="required"`` without evidence
must end the turn in ``clarify`` or ``honest_refusal``, never in ``answer``. Prose without
proof is exactly what the invariant forbids, so this test owns the decision, not the prompt.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from tests.support.invariants import require_module

_SPEC = "SPEC-001 §4 / SPEC-004 §4"
_SELECTORS = "palatium_ai.application.orchestration.selectors"
_EVIDENCE = "palatium_ai.domain.agents.evidence"


def _selectors() -> Any:
    return require_module(_SELECTORS, symbol="decide_after_worker", spec=_SPEC)


def _evidence() -> Any:
    return require_module(_EVIDENCE, symbol="WorkerResult", spec="SPEC-001 §4")


def _coverage(module: Any, *, findings: int) -> Any:
    return module.Coverage(
        unit_kind="page",
        units_total=1,
        units_read=1,
        findings_total=findings,
        findings_with_evidence=findings,
        requirements_total=0,
        requirements_met=0,
    )


def _answerable_result() -> Any:
    evidence = _evidence()
    finding = evidence.Finding(
        claim="Срок хранения в договоре не указан",
        kind="gap",
        evidence=(
            evidence.Evidence(
                attachment_id=uuid4(),
                page=1,
                quote="срок хранения в договоре не указан",
            ),
        ),
    )
    return evidence.WorkerResult(status="success", findings=(finding,), coverage=_coverage(evidence, findings=1))


def _empty_result() -> Any:
    evidence = _evidence()
    return evidence.WorkerResult(
        status="no_evidence",
        findings=(),
        missing=("attachment_text",),
        coverage=_coverage(evidence, findings=0),
    )


def test_required_grounding_without_evidence_never_answers() -> None:
    disposition = _selectors().decide_after_worker(_empty_result(), grounding="required")
    assert disposition in {"clarify", "honest_refusal"}, (
        f"I2: grounding=required with no evidence returned {disposition!r}; the only honest outcomes are clarify / honest_refusal"
    )


def test_required_grounding_with_evidence_answers() -> None:
    """The guard must be conditional: a constant refusal is not a contract either."""
    disposition = _selectors().decide_after_worker(_answerable_result(), grounding="required")
    assert disposition == "answer"
