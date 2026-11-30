# tests/unit/test_turn_reasoning_worker_projection.py

"""I19: the turn audit reports the measured ``WorkerResult``, not the transport status.

H0 proved the defect from data (docs/audit/harness-audit-2026-11-20.md, T7/T8): all 155
checkpointed successes carried ``worker_result=None``, yet ``agent.turn.reasoning`` printed
``worker_status=success`` and ``worker_findings_count=0``. The field named "worker status"
was reading ``AgentOutput.status`` and the field named "findings" was reading the analyst
branch's quote list, which is empty on the researcher path by construction.

Three states must stay distinguishable, and only the third may look like zero:
``unmeasured`` (no WorkerResult), ``success`` with findings, and found-nothing (which I1
forbids as ``success`` and which must arrive as ``partial``/``no_evidence`` with ``missing``).
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from palatium_ai.application.services.turn_reasoning_audit import _worker_fields
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.agents.researcher import ResearcherTaskResult


def _coverage() -> Coverage:
    return Coverage(
        unit_kind="section",
        units_total=3,
        units_read=3,
        findings_total=1,
        findings_with_evidence=1,
        requirements_total=0,
        requirements_met=0,
    )


def _finding() -> Finding:
    return Finding(
        claim="Срок ответа — 30 дней",
        kind="fact",
        evidence=(
            Evidence(
                attachment_id=uuid4(),
                quote="ответ направляется в течение 30 календарных дней",
            ),
        ),
    )


def _execution(*, status: str, worker_result: WorkerResult | None) -> ResearcherTaskResult:
    return ResearcherTaskResult(
        task_id="turn-1",
        agent_role="researcher",
        status=status,  # type: ignore[arg-type]  # the literal union is checked by pydantic
        confidence=0.9,
        worker_kind="researcher",
        worker_findings=(),
        worker_result=worker_result,
    )


def test_unmeasured_is_a_third_state_not_zero() -> None:
    fields = _worker_fields({"execution": _execution(status="success", worker_result=None)})  # type: ignore[typeddict-item]

    assert fields["worker_status"] == "unmeasured"
    assert fields["worker_findings_count"] is None
    # The transport status is still available under its own name, never as "worker status".
    assert fields["worker_transport_status"] == "success"


def test_a_measured_result_wins_over_the_transport_status() -> None:
    measured = WorkerResult(status="partial", findings=(_finding(),), coverage=_coverage())
    fields = _worker_fields({"execution": _execution(status="success", worker_result=measured)})  # type: ignore[typeddict-item]

    assert fields["worker_status"] == "partial", "I19: worker_status must read WorkerResult.status"
    assert fields["worker_findings_count"] == 1
    assert fields["worker_transport_status"] == "success"


def test_no_execution_at_all_is_unmeasured_not_none() -> None:
    fields = _worker_fields({})  # type: ignore[typeddict-item]

    assert fields["worker_status"] == "unmeasured"
    assert fields["worker_findings_count"] is None
    assert fields["worker_transport_status"] is None


def test_a_zero_findings_success_cannot_be_constructed() -> None:
    """The contract, not the log, is what forbids a confident empty answer (I1)."""
    with pytest.raises(ValueError):
        WorkerResult(status="success", findings=(), coverage=_coverage())


def test_a_mis_shaped_execution_fails_loudly_instead_of_looking_measured() -> None:
    """C3: ``getattr(execution, "worker_result", None)`` swallowed a wrong attribute name.

    A silent default made a typing mistake indistinguishable from "no worker result":
    the log said ``worker_status=unmeasured`` (or, before I19, ``success`` at 0 findings)
    while the real object carried something else. The projection reads the model's own
    fields, so an object that is not the model fails here — loudly, at the log line.
    """

    class _RenamedWorkerResultField:
        """Everything the projection reads except the measured record itself."""

        status = "success"
        worker_kind = "researcher"
        worker_language = "ru"

    with pytest.raises(AttributeError):
        _worker_fields({"execution": _RenamedWorkerResultField()})  # type: ignore[typeddict-item]
