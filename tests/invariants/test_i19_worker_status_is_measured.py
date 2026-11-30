# tests/invariants/test_i19_worker_status_is_measured.py

"""I19 — a field named ``worker_status`` reports the measured ``WorkerResult`` (SPEC-001 §5).

The defect is not "a wrong number": it is a *shadow projection*. ``agent.turn.reasoning``
printed ``worker_status=success`` and ``worker_findings_count=0`` while the checkpoint held
``worker_result=None``, so 155 of 155 successes looked measured (H0 audit T7). A field that
borrows the transport status cannot be told apart from a measured verdict except in
``worker_result`` — and that is exactly what I1/I7 forbid.

| Seam | Production point | Mutation that must turn this module red |
|---|---|---|
| reasoning event | ``turn_reasoning_audit._worker_fields`` | read ``execution.status`` as ``worker_status`` |
| worker event | ``nodes._record_worker_execution`` | emit ``status`` instead of ``transport_status`` |
| third state | both | fall back to ``0`` / ``None`` instead of ``unmeasured`` |
"""

from __future__ import annotations

import ast

from pathlib import Path

from palatium_ai.application.services.turn_reasoning_audit import _worker_fields
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.agents.researcher import ResearcherTaskResult

_ROOT = Path(__file__).resolve().parents[2]
_AUDIT = _ROOT / "src/palatium_ai/application/services/turn_reasoning_audit.py"
_NODES = _ROOT / "src/palatium_ai/application/orchestration/nodes.py"


def _coverage() -> Coverage:
    return Coverage(
        unit_kind="section",
        units_total=2,
        units_read=2,
        findings_total=1,
        findings_with_evidence=1,
        requirements_total=0,
        requirements_met=0,
    )


def _finding() -> Finding:
    return Finding(
        claim="Срок — 30 дней",
        kind="fact",
        evidence=(Evidence(attachment_id=__import__("uuid").uuid4(), quote="в течение 30 календарных дней"),),
    )


def _execution(*, status: str, worker_result: WorkerResult | None) -> ResearcherTaskResult:
    return ResearcherTaskResult(
        task_id="turn-i19",
        agent_role="researcher",
        status=status,  # type: ignore[arg-type]
        confidence=0.9,
        worker_kind="researcher",
        worker_result=worker_result,
    )


def test_an_unmeasured_turn_says_unmeasured_not_zero() -> None:
    fields = _worker_fields({"execution": _execution(status="success", worker_result=None)})  # type: ignore[typeddict-item]

    assert fields["worker_status"] == "unmeasured"
    assert fields["worker_findings_count"] is None, "I7: an absent measurement is not zero"


def test_a_measured_verdict_is_reported_verbatim() -> None:
    measured = WorkerResult(status="partial", findings=(_finding(),), coverage=_coverage())
    fields = _worker_fields({"execution": _execution(status="success", worker_result=measured)})  # type: ignore[typeddict-item]

    assert fields["worker_status"] == "partial"
    assert fields["worker_findings_count"] == 1


def _function_source(path: Path, name: str) -> str:
    module = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(module):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(path.read_text(encoding="utf-8"), node) or ""
    raise AssertionError(f"{name} is missing from {path}")


def test_the_reasoning_projection_reads_worker_result() -> None:
    source = _function_source(_AUDIT, "_worker_fields")

    assert "worker_result" in source, "I19: the projection must read the measured record"
    assert '"unmeasured"' in source, "I19: absence has its own state, not 0/None"


def test_the_worker_event_does_not_name_the_transport_status_worker_status() -> None:
    source = _function_source(_NODES, "_record_worker_execution")

    assert '"transport_status"' in source, "the transport status needs its own name"
    assert '"worker_status": measured.status' in source, "I19: worker_status comes from WorkerResult"
    assert '"status": result.status' not in source, "I19: no shadow field named status"
