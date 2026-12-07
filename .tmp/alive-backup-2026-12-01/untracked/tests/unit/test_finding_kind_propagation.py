# tests/unit/test_finding_kind_propagation.py

"""Finding.kind survives map notes and claim proposals (alive wave3 / document_analysis)."""

from __future__ import annotations

from uuid import uuid4

from palatium_ai.application.agents.formatter.grounded_render import render_grounded_document
from palatium_ai.application.services.evidence_measure import (
    coerce_finding_kind,
    findings_from_answer,
)
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.grounded_answer import GroundedAnswerPolicy

ATTACHMENT = uuid4()
BODY = (
    "Договор хранения заключается в письменной форме. "
    "Срок хранения в договоре не указан. "
    "Стороны несут ответственность за сохранность имущества."
)


def test_coerce_finding_kind_closed_set() -> None:
    assert coerce_finding_kind("risk") == "risk"
    assert coerce_finding_kind("unknown") == "fact"
    assert coerce_finding_kind(None) == "fact"


def test_map_note_kind_prefix_becomes_finding_kind() -> None:
    notes = (
        "[fact] Договор хранения заключается в письменной форме.\n"
        "[gap] Срок хранения в договоре не указан.\n"
        "[risk] Стороны несут ответственность за сохранность имущества."
    )
    findings = findings_from_answer(notes, attachment_id=ATTACHMENT, source_text=BODY)
    kinds = {finding.kind for finding in findings}
    assert kinds == {"fact", "gap", "risk"}
    assert all(finding.evidence[0].quote in BODY for finding in findings)


def test_grounded_document_analysis_gets_multiple_kind_sections() -> None:
    """Diversified kinds earn document_analysis sections — not a single «Факты» list."""
    quote_fact = "Договор хранения заключается в письменной форме."
    quote_gap = "Срок хранения в договоре не указан."
    quote_risk = "Стороны несут ответственность за сохранность имущества."
    findings = (
        Finding(
            claim="Письменная форма",
            kind="fact",
            evidence=(Evidence(attachment_id=ATTACHMENT, quote=quote_fact),),
        ),
        Finding(
            claim="Срок не указан",
            kind="gap",
            evidence=(Evidence(attachment_id=ATTACHMENT, quote=quote_gap),),
        ),
        Finding(
            claim="Ответственность сторон",
            kind="risk",
            evidence=(Evidence(attachment_id=ATTACHMENT, quote=quote_risk),),
        ),
    )
    worker = WorkerResult(
        status="success",
        findings=findings,
        coverage=Coverage(
            unit_kind="paragraph",
            units_total=3,
            units_read=3,
            findings_total=3,
            findings_with_evidence=3,
            requirements_total=0,
            requirements_met=0,
        ),
    )
    task = FormatterInput(
        task_id="t1",
        context_packet=ContextPacket(
            task_id="t1",
            user_text="сделай полный разбор файла",
            task_kind="knowledge_request",
            route="researcher",
            route_plan="analyze",
            requires_mcp=False,
            candidate_capabilities=(),
            execution_plan=ToolExecutionPlan(
                strategy="retrieve_then_reason",
                requires_tool_call=False,
                rationale="doc",
            ),
            context_summary="doc",
            response_shape="document_analysis",
            grounding="required",
        ),
        worker_result=worker,
        response_locale="ru",
    )
    decision = GroundedAnswerPolicy.decide(
        worker_result=worker,
        task_kind="knowledge_request",
        grounding="required",
        response_shape="document_analysis",
        missing=(),
    )
    document = render_grounded_document(task, decision=decision, confidence=0.8)
    assert document is not None
    headings = [block.text for block in document.blocks if getattr(block, "type", None) == "heading"]
    assert len(headings) >= 3
    joined = " ".join(headings).lower()
    assert "факт" in joined
    assert "риск" in joined or "пробел" in joined
