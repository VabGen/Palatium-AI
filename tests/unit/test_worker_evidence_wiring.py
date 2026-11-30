"""Runtime wiring for the I1 measurement (SPEC-001 §5).

The invariant is enforced in the domain, and the producer is pure — but neither matters if the
graph never calls them. These tests pin the three joins that can silently come apart: the
attachment id lifted from the tool envelope, the ``WorkerResult`` assembled by the bridge, and
the metric emitted by the worker-execution log.
"""

from __future__ import annotations

import json

from uuid import uuid4

import pytest

from palatium_ai.application.agents.researcher.mcp_path import _read_attachment_id
from palatium_ai.application.orchestration.agent_bridge import _measured_worker_result
from palatium_ai.application.orchestration.nodes import _record_worker_execution
from palatium_ai.application.tools.mcp import MCPToolCallOutcome
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.agents.researcher import ResearcherOutput, ResearcherTaskResult

BODY = "Договор хранения заключается в письменной форме.\nСрок хранения в договоре не указан."


def _coverage(*, findings: int, with_evidence: int | None = None) -> Coverage:
    return Coverage(
        unit_kind="paragraph",
        units_total=2,
        units_read=1,
        findings_total=findings,
        findings_with_evidence=findings if with_evidence is None else with_evidence,
        requirements_total=0,
        requirements_met=0,
    )


def _finding(attachment_id: object) -> Finding:
    return Finding(
        claim="Срок хранения в договоре не указан.",
        kind="fact",
        evidence=(Evidence(attachment_id=attachment_id, quote="Срок хранения в договоре не указан."),),  # type: ignore[arg-type]
    )


def _task_result(*, status: str, worker_result: WorkerResult | None) -> ResearcherTaskResult:
    return ResearcherTaskResult(
        task_id="t1",
        agent_role="researcher",
        status=status,  # type: ignore[arg-type]
        confidence=0.9,
        worker_result=worker_result,
    )


def test_read_attachment_id_is_lifted_from_the_envelope() -> None:
    attachment_id = uuid4()
    envelope = json.dumps(
        {
            "tool": "read_attachment",
            "attachment_id": str(attachment_id),
            "filename": "договор.pdf",
            "fenced_text": BODY,
        }
    )
    outcome = MCPToolCallOutcome(content=[{"type": "text", "text": envelope}])

    assert _read_attachment_id(outcome, server_name="platform", tool_name="read_attachment") == attachment_id
    # Other tools carry no attachment identity; guessing one would misattribute evidence.
    assert _read_attachment_id(outcome, server_name="platform", tool_name="search_knowledge") is None


def test_read_attachment_id_survives_null_optional_telemetry() -> None:
    """Identity must not depend on telemetry the producer legitimately omits (H0 T7, I1/§5).

    Live payloads carry ``"ocr_engine": null``. When the frozen envelope rejected that, the id
    was never lifted, so every measured-able turn silently became "unmeasured".
    """
    attachment_id = uuid4()
    envelope = json.dumps(
        {
            "tool": "read_attachment",
            "attachment_id": str(attachment_id),
            "filename": "договор.pdf",
            "ocr_applied": False,
            "ocr_cached": True,
            "ocr_engine": None,
            "extract_status": "text_ok",
            "fenced_text": BODY,
        }
    )
    outcome = MCPToolCallOutcome(content=[{"type": "text", "text": envelope}])

    assert _read_attachment_id(outcome, server_name="platform", tool_name="read_attachment") == attachment_id


def test_bridge_builds_a_measured_result_only_when_the_body_is_known() -> None:
    attachment_id = uuid4()
    measured = _measured_worker_result(
        ResearcherOutput(
            summary="Срок хранения в договоре не указан.",
            confidence=0.9,
            evidence_excerpt=BODY,
            evidence_attachment_id=attachment_id,
        )
    )
    assert measured is not None
    assert measured.status == "success"
    assert measured.findings[0].evidence[0].attachment_id == attachment_id

    unmeasured = _measured_worker_result(
        ResearcherOutput(summary="Срок хранения в договоре не указан.", confidence=0.9, evidence_excerpt=BODY)
    )
    assert unmeasured is None, "no attachment id means no evidence, not invented evidence"


def test_success_over_zero_measured_findings_is_counted_as_missing() -> None:
    before = agent_metrics.worker_evidence_count(worker_kind="researcher", outcome="missing")
    empty = WorkerResult(status="no_evidence", missing=("evidence_quotes_not_verbatim",), coverage=_coverage(findings=0))
    _record_worker_execution(_task_result(status="success", worker_result=empty))

    assert agent_metrics.worker_evidence_count(worker_kind="researcher", outcome="missing") == before + 1


def test_evidence_backed_success_is_counted_separately() -> None:
    before = agent_metrics.worker_evidence_count(worker_kind="researcher", outcome="evidence_backed")
    backed = WorkerResult(status="success", findings=(_finding(uuid4()),), coverage=_coverage(findings=1))
    _record_worker_execution(_task_result(status="success", worker_result=backed))

    assert agent_metrics.worker_evidence_count(worker_kind="researcher", outcome="evidence_backed") == before + 1


@pytest.mark.parametrize("status", ("partial", "failure"))
def test_only_successes_are_graded_for_evidence(status: str) -> None:
    """I1 is about ``success``; a partial answer citing nothing is honest, not defective."""
    before = agent_metrics.worker_evidence_count(
        worker_kind="researcher", outcome="missing"
    ) + agent_metrics.worker_evidence_count(worker_kind="researcher", outcome="evidence_backed")
    empty = WorkerResult(status="no_evidence", missing=("evidence_quotes_not_verbatim",), coverage=_coverage(findings=0))
    _record_worker_execution(_task_result(status=status, worker_result=empty))

    after = agent_metrics.worker_evidence_count(
        worker_kind="researcher", outcome="missing"
    ) + agent_metrics.worker_evidence_count(worker_kind="researcher", outcome="evidence_backed")
    assert after == before


def test_unmeasured_turns_do_not_emit_an_evidence_verdict() -> None:
    """A turn with no attachment body has no findings to count — silence, not a fake zero (I7)."""
    before_missing = agent_metrics.worker_evidence_count(worker_kind="researcher", outcome="missing")
    before_backed = agent_metrics.worker_evidence_count(worker_kind="researcher", outcome="evidence_backed")
    _record_worker_execution(_task_result(status="success", worker_result=None))

    assert agent_metrics.worker_evidence_count(worker_kind="researcher", outcome="missing") == before_missing
    assert agent_metrics.worker_evidence_count(worker_kind="researcher", outcome="evidence_backed") == before_backed
