"""Probe: does the response_shape label change the measured values or the heading?"""

from __future__ import annotations

import sys
from uuid import UUID, uuid4

sys.path.insert(0, r"d:\project\palatium-ai")

from palatium_ai.application.agents.formatter import grounded_render  # noqa: E402
from palatium_ai.domain.agents.context_packet import ContextPacket  # noqa: E402
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult  # noqa: E402
from palatium_ai.domain.agents.formatter import FormatterInput  # noqa: E402
from palatium_ai.domain.mcp.models import ToolExecutionPlan  # noqa: E402
from palatium_ai.domain.policies.grounded_answer import GroundedAnswerPolicy  # noqa: E402

AID = uuid4()
QUOTE_A = "Поставщик: ООО «Вектр», УНП 190000001"
QUOTE_B = "Покупатель: ООО «Ромашка», УНП 190000002"


def _finding(claim: str, quote: str) -> Finding:
    return Finding(claim=claim, kind="fact", evidence=(Evidence(attachment_id=AID, page=1, quote=quote),))


def _task(shape: str, *, worker: WorkerResult) -> FormatterInput:
    return FormatterInput(
        task_id="t",
        context_packet=ContextPacket(
            task_id="t",
            user_text="кто стороны договора",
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


worker = WorkerResult(
    status="success",
    findings=(_finding("Поставщик: ООО «Вектр», УНП 190000001", QUOTE_A), _finding("Покупатель: ООО «Ромашка», УНП 190000002", QUOTE_B)),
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

for shape in ("auto", "inventory", "document_analysis", "prose", "plan"):
    task = _task(shape, worker=worker)
    decision = GroundedAnswerPolicy.decide(
        worker_result=worker,
        task_kind="knowledge_request",
        grounding="required",
        response_shape=shape,  # type: ignore[arg-type]
        missing=(),
    )
    doc = grounded_render.render_grounded_document(task, decision=decision, confidence=0.8)
    print(f"=== shape={shape} renderable={decision.renderable} doc={'None' if doc is None else len(doc.blocks)}")
    if doc is None:
        continue
    for block in doc.blocks:
        kind = block.type
        if kind == "list":
            items = [item.text for item in block.items]  # type: ignore[attr-defined]
            print(f"  list head=none items={items}")
        elif kind == "heading":
            print(f"  heading={block.text!r}")  # type: ignore[attr-defined]
        elif kind == "paragraph":
            print(f"  paragraph={block.text!r}")  # type: ignore[attr-defined]
        else:
            print(f"  {kind}={block!r}")
