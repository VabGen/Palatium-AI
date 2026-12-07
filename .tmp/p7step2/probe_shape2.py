"""Probe 2: what does the *user* read per shape label?"""

from __future__ import annotations

import sys
from uuid import uuid4

sys.path.insert(0, r"d:\project\palatium-ai")

from palatium_ai.application.agents.formatter import grounded_render  # noqa: E402
from palatium_ai.application.agents.formatter.document_markdown import document_to_markdown  # noqa: E402
from palatium_ai.domain.agents.context_packet import ContextPacket  # noqa: E402
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult  # noqa: E402
from palatium_ai.domain.agents.formatter import FormatterInput  # noqa: E402
from palatium_ai.domain.mcp.models import ToolExecutionPlan  # noqa: E402
from palatium_ai.domain.policies.grounded_answer import GroundedAnswerPolicy  # noqa: E402

AID = uuid4()
QUOTE_A = "Поставщик: ООО «Вектр», УНП 190000001"
QUOTE_B = "Покупатель: ООО «Ромашка», УНП 190000002"


def _task(shape: str) -> FormatterInput:
    return FormatterInput(
        task_id="t",
        context_packet=ContextPacket(
            task_id="t",
            user_text="стороны договора",
            task_kind="knowledge_request",
            route="researcher",
            route_plan="answer",
            requires_mcp=False,
            execution_plan=ToolExecutionPlan(strategy="reason_only", requires_tool_call=False, rationale="r"),
            context_summary="s",
            response_shape=shape,  # type: ignore[arg-type]
        ),
        worker_summary="d",
        worker_result=worker,
        worker_missing=(),
        response_locale="ru-RU",
        requires_review=False,
    )


def _f(claim: str, quote: str) -> Finding:
    return Finding(claim=claim, kind="fact", evidence=(Evidence(attachment_id=AID, page=1, quote=quote),))


worker = WorkerResult(
    status="success",
    findings=(
        _f("Поставщик: ООО «Вектр», УНП 190000001", QUOTE_A),
        _f("Покупатель: ООО «Ромашка», УНП 190000002", QUOTE_B),
    ),
    coverage=Coverage(
        unit_kind="page",
        units_total=1,
        units_read=1,
        findings_total=2,
        findings_with_evidence=2,
        requirements_total=0,
        requirements_met=0,
    ),
)

for shape in ("auto", "inventory", "document_analysis", "prose"):
    task = _task(shape)
    decision = GroundedAnswerPolicy.decide(
        worker_result=worker,
        task_kind="knowledge_request",
        grounding="required",
        response_shape=shape,  # type: ignore[arg-type]
        missing=(),
    )
    doc = grounded_render.render_grounded_document(task, decision=decision, confidence=0.8)
    assert doc is not None
    print(f"=== shape={shape}")
    print(document_to_markdown(doc))
    for b in doc.blocks:
        if b.type == "list":
            print("   items:", [(i.text, i.emphasis) for i in b.items])
    print()
