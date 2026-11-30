"""The fence path knows which file it answered over, so it must say so (I1, SPEC-001 §5).

Live defect (H0 audit T7): 155/155 successes carried ``worker_result=None``. Half of the turns
that *did* hold a body were answered over the thread fence — ``untrusted_context`` with
``source=attachment:<uuid>:<name>`` headers — and the LLM path set ``evidence_excerpt`` but never
``evidence_attachment_id``. The bridge therefore had nothing to measure against, and a
measurable answer was recorded as "unmeasured" (not a violation, but also not a measurement).

Identity comes from the fence header, the same SoT the JIT re-read uses. One file → that id.
Two files → ``None``: picking one of two is a guess, and a guess is what I1 forbids.
"""

from __future__ import annotations

import json

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from palatium_ai.application.agents.researcher.config import RESEARCHER_CONFIG
from palatium_ai.application.agents.researcher.llm_research import run_llm_research
from palatium_ai.application.orchestration.agent_bridge import _measured_worker_result
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.contracts import AgentContext
from palatium_ai.domain.agents.messages import AgentOutput
from palatium_ai.domain.agents.researcher import ResearcherInput, ResearcherOutput
from palatium_ai.domain.mcp.models import ToolExecutionPlan

_BODY = "Договор оказания услуг заключён 15 января 2026 года.\nСрок хранения в договоре не указан."
_QUOTE = "Срок хранения в договоре не указан."


class _Harness:
    def __init__(self, summary: str) -> None:
        self.summary = summary
        self.calls = 0

    async def call_llm(self, *_args: object, **_kwargs: object) -> SimpleNamespace:
        self.calls += 1
        return SimpleNamespace(
            content=json.dumps(
                {"summary": self.summary, "confidence": 0.9, "sources_used": []},
                ensure_ascii=False,
            )
        )


def _fence(attachment_id: UUID, name: str) -> str:
    return f"<<<UNTRUSTED_TOOL_OUTPUT source=attachment:{attachment_id}:{name}>>>\n{_BODY}\n<<<END_UNTRUSTED_TOOL_OUTPUT>>>"


def _packet(untrusted_context: str) -> ContextPacket:
    return ContextPacket(
        task_id="t-fence",
        user_text="что сказано про срок хранения?",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="answer over the attached file",
        requires_mcp=False,
        execution_plan=ToolExecutionPlan(
            strategy="reason_only",
            capability="attachments",
            requires_tool_call=False,
            rationale="test",
        ),
        context_summary="thread file in the fence",
        untrusted_context=untrusted_context,
    )


async def _run(untrusted_context: str) -> AgentOutput:
    return await run_llm_research(
        config=RESEARCHER_CONFIG,
        harness=_Harness(_QUOTE),  # type: ignore[arg-type]
        tool_executor=object(),  # type: ignore[arg-type]
        mcp_registry=None,
        mcp_tool_call_repository=None,
        task_input=ResearcherInput(task_id="t-fence", context_packet=_packet(untrusted_context)),
        context=AgentContext(thread_id="thread-1", user_id="user-1"),
        skill_catalog="",
        task_id=uuid4(),
        agent_role="researcher",
    )


@pytest.mark.asyncio()
async def test_single_fence_answer_is_measured_against_its_own_file() -> None:
    attachment_id = uuid4()

    output = await _run(_fence(attachment_id, "Договор_оказания_услуг.docx"))

    assert isinstance(output.output, ResearcherOutput)
    assert output.output.evidence_attachment_id == attachment_id

    measured = _measured_worker_result(output.output)
    assert measured is not None, "a body in hand must produce a measurement, not 'unmeasured'"
    assert measured.status == "success"
    assert measured.findings[0].evidence[0].attachment_id == attachment_id


@pytest.mark.asyncio()
async def test_two_fences_are_not_attributed_to_one_file() -> None:
    first, second = uuid4(), uuid4()
    fence = "\n".join(
        (_fence(first, "Договор_1.docx"), _fence(second, "Договор_2.docx")),
    )

    output = await _run(fence)

    assert isinstance(output.output, ResearcherOutput)
    assert output.output.evidence_attachment_id is None, "two files, one body: no single id to cite"
    assert _measured_worker_result(output.output) is None
