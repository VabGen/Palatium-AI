# tests/unit/test_bounded_loop_execution.py

"""ADR 0033: the bounded loop's runtime behaviour, driven through the real call seam.

The harness only ever sees the two prompts it would see in production (a selection step and
the synthesis), and every tool call goes through ``invoke_mcp_tool`` with a stub registry —
so these tests assert the property the ADR actually promises: the loop stops on its goal or
on its budget, never exceeds the table's ceilings, and never invents an id.
"""

from __future__ import annotations

import json

from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING
from uuid import UUID

import pytest

from palatium_ai.application.agents.researcher.bounded_loop import (
    LoopObservation,
    _final_observation,
    _read_only_candidates,
    try_bounded_tool_loop,
)
from palatium_ai.application.agents.researcher.config import RESEARCHER_CONFIG
from palatium_ai.application.agents.researcher.mcp_path import McpPathDeps
from palatium_ai.application.orchestration.policy import tool_selection_budget
from palatium_ai.application.services.mcp_capabilities import MCPCapabilityIndex
from palatium_ai.application.tools.mcp import MCPToolCallOutcome
from palatium_ai.core.observability.tool_selection_trace import (
    current_tool_selection_trace,
    tool_selection_trace_scope,
)
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.researcher import ResearcherInput
from palatium_ai.domain.mcp.models import (
    MCPToolCall,
    MCPToolDescriptor,
    MCPToolResult,
    MCPToolSummary,
    ToolExecutionPlan,
)
from palatium_ai.domain.mcp.platform_schemas import PLATFORM_READ_ATTACHMENT_SCHEMA
from palatium_ai.domain.memory.tool_output import wrap_untrusted_tool_output
from palatium_ai.domain.policies.types import TaskKind

if TYPE_CHECKING:
    from collections.abc import Sequence

_ATTACHMENT_ID = "7f3d2c9a-1b44-4e5f-9a10-2c8d6e5f4a3b"
_INVENTED_ID = "11111111-2222-4333-8444-555555555555"
_BODY = "ДОГОВОР № 15/2026. Поставщик обязуется поставить товар до 01.03.2026."
_TASK_UUID = UUID("aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")


def _packet(*, task_kind: TaskKind = "knowledge_request") -> ContextPacket:
    return ContextPacket(
        task_id="t-loop",
        user_text="какие реквизиты договора",
        task_kind=task_kind,
        route="researcher",
        route_plan="read then reason",
        requires_mcp=True,
        candidate_capabilities=("search",),
        response_shape="auto",
        context_summary="thread file",
        execution_plan=ToolExecutionPlan(
            strategy="retrieve_then_reason",
            capability="attachments",
            server_name="platform",
            tool_name="read_attachment",
            requires_tool_call=True,
            rationale="test",
        ),
        untrusted_context=wrap_untrusted_tool_output(_BODY, source=f"attachment:{_ATTACHMENT_ID}:Договор.docx"),
    )


def _read_descriptor() -> MCPToolDescriptor:
    return MCPToolDescriptor(
        name="read_attachment",
        description="Читает вложение",
        input_schema=PLATFORM_READ_ATTACHMENT_SCHEMA,
    )


def _write_descriptor() -> MCPToolDescriptor:
    return MCPToolDescriptor(
        name="create_document",
        description="Создаёт документ",
        input_schema={"type": "object", "properties": {"title": {"type": "string"}}},
    )


class _Registry:
    """Minimal registry: one platform read tool, one EDMS write tool."""

    def __init__(self, *, call_result: MCPToolCallOutcome | None = None) -> None:
        self.calls: list[str] = []
        self.call_result = call_result or MCPToolCallOutcome(
            content=[{"type": "text", "text": json.dumps({"attachment_id": _ATTACHMENT_ID, "text": _BODY})}]
        )

    def list_servers(self) -> list[str]:
        return ["platform", "edms"]

    async def list_tools(self, server_name: str) -> list[MCPToolDescriptor]:
        return [_read_descriptor()] if server_name == "platform" else [_write_descriptor()]

    async def list_tool_summaries(self, server_name: str) -> list[MCPToolSummary]:
        tools = await self.list_tools(server_name)
        return [tool.to_summary() for tool in tools]

    async def get_tool(self, server_name: str, tool_name: str) -> MCPToolDescriptor | None:
        for tool in await self.list_tools(server_name):
            if tool.name == tool_name:
                return tool
        return None

    async def call_tool(
        self,
        server_name: str,
        tool_call: MCPToolCall,
        *,
        allow_unpinned: bool = False,
    ) -> MCPToolResult:
        self.calls.append(f"{server_name}.{tool_call.name}")
        return MCPToolResult(content=self.call_result.content, is_error=self.call_result.is_error)


class _ToolExecutor:
    """Pass-through executor: the loop's call goes straight to the stub registry."""

    async def try_execute(
        self,
        _tool: str,
        params: object,
        handler: object,
        *,
        context: object | None = None,
    ) -> object:
        _ = context
        return await handler(params)  # type: ignore[operator]


class _Harness:
    """Scripted two-phase harness: selection steps, then one synthesis."""

    def __init__(self, steps: Sequence[dict[str, object]]) -> None:
        self._steps = list(steps)
        self.selection_prompts: list[str] = []
        self.synthesis_calls = 0
        self.usage = SimpleNamespace(total_tokens=100)

    async def call_llm(self, *_args: object, **kwargs: object) -> SimpleNamespace:
        model = kwargs.get("response_model")
        messages = _args[1]
        assert isinstance(messages, list)
        if model is not None and getattr(model, "__name__", "") == "BoundedStepWire":
            self.selection_prompts.append("\n".join(str(message.content) for message in messages if hasattr(message, "content")))
            step = self._steps.pop(0) if self._steps else {"action": "need_user", "reason": "out"}
            return SimpleNamespace(content=json.dumps(step, ensure_ascii=False), usage=self.usage)
        self.synthesis_calls += 1
        payload = {
            "summary": "Реквизиты договора: поставка до 01.03.2026.",
            "findings": [{"claim": "поставка до 01.03.2026", "quote": "поставить товар до 01.03.2026", "kind": "fact"}],
            "confidence": 0.8,
            "sources_used": ["mcp:platform.read_attachment"],
        }
        return SimpleNamespace(content=json.dumps(payload, ensure_ascii=False), usage=self.usage)


def _deps(harness: _Harness, registry: _Registry) -> McpPathDeps:
    index = MCPCapabilityIndex(registry)  # type: ignore[arg-type]
    return McpPathDeps(
        config=RESEARCHER_CONFIG,
        harness=harness,  # type: ignore[arg-type]
        mcp_registry=registry,  # type: ignore[arg-type]
        capability_index=index,
        tool_executor=_ToolExecutor(),  # type: ignore[arg-type]
        argument_builder=SimpleNamespace(),  # type: ignore[arg-type]
        mcp_tool_call_repository=None,
        agent_role="researcher",
        bounded_tool_selection=True,
    )


def _first_call_step(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "assessment": "в наблюдениях пусто",
        "goal_satisfied": False,
        "action": "call",
        "tool": "platform.read_attachment",
        "arguments": {"attachment_id": _ATTACHMENT_ID},
    }
    payload.update(overrides)
    return payload


@pytest.mark.asyncio()
async def test_loop_calls_the_read_tool_then_answers() -> None:
    harness = _Harness([_first_call_step(), {"goal_satisfied": True, "action": "answer"}])
    registry = _Registry()
    with tool_selection_trace_scope():
        output = await try_bounded_tool_loop(
            _deps(harness, registry),
            ResearcherInput(task_id="t-loop", context_packet=_packet()),
            SimpleNamespace(thread_id="th", user_id="u", org_id="o"),  # type: ignore[arg-type]
            _TASK_UUID,
        )
        trace = current_tool_selection_trace()

    assert output is not None
    assert registry.calls == ["platform.read_attachment"]
    assert harness.synthesis_calls >= 1
    assert trace is not None
    assert trace.stop_reason == "goal_satisfied"
    assert trace.hops == 1
    assert trace.steps == ["platform.read_attachment"]


@pytest.mark.asyncio()
async def test_loop_never_exceeds_the_hop_ceiling() -> None:
    harness = _Harness([_first_call_step() for _ in range(10)])
    registry = _Registry()
    with tool_selection_trace_scope():
        await try_bounded_tool_loop(
            _deps(harness, registry),
            ResearcherInput(task_id="t-hops", context_packet=_packet()),
            SimpleNamespace(thread_id="th", user_id="u", org_id="o"),  # type: ignore[arg-type]
            _TASK_UUID,
        )
        trace = current_tool_selection_trace()

    budget = tool_selection_budget("knowledge_request")
    assert budget is not None
    assert len(registry.calls) == budget.max_tool_hops
    assert trace is not None
    assert trace.stop_reason == "hop_budget"


@pytest.mark.asyncio()
async def test_invented_id_falls_back_to_the_pipeline() -> None:
    harness = _Harness([_first_call_step(arguments={"attachment_id": _INVENTED_ID})])
    registry = _Registry()
    with tool_selection_trace_scope():
        output = await try_bounded_tool_loop(
            _deps(harness, registry),
            ResearcherInput(task_id="t-invent", context_packet=_packet()),
            SimpleNamespace(thread_id="th", user_id="u", org_id="o"),  # type: ignore[arg-type]
            _TASK_UUID,
        )
        trace = current_tool_selection_trace()

    assert output is None
    assert registry.calls == []
    assert trace is not None
    assert trace.stop_reason == "invalid_step"
    assert trace.rejection == "invented_id"


@pytest.mark.asyncio()
async def test_non_knowledge_intent_never_enters_the_loop() -> None:
    harness = _Harness([_first_call_step()])
    registry = _Registry()
    output = await try_bounded_tool_loop(
        _deps(harness, registry),
        ResearcherInput(task_id="t-multi", context_packet=_packet(task_kind="multi_step_workflow")),
        SimpleNamespace(thread_id="th", user_id="u", org_id="o"),  # type: ignore[arg-type]
        _TASK_UUID,
    )
    assert output is None
    assert harness.selection_prompts == []


@pytest.mark.asyncio()
async def test_flag_off_is_the_pipeline() -> None:
    harness = _Harness([_first_call_step()])
    registry = _Registry()
    off = replace(_deps(harness, registry), bounded_tool_selection=False)
    assert (
        await try_bounded_tool_loop(
            off,
            ResearcherInput(task_id="t-off", context_packet=_packet()),
            SimpleNamespace(thread_id="th", user_id="u", org_id="o"),  # type: ignore[arg-type]
            _TASK_UUID,
        )
        is None
    )


@pytest.mark.asyncio()
async def test_candidate_set_excludes_writes_and_hitl_tools() -> None:
    index = MCPCapabilityIndex(_Registry())  # type: ignore[arg-type]
    deps = McpPathDeps(
        config=RESEARCHER_CONFIG,
        harness=SimpleNamespace(),  # type: ignore[arg-type]
        mcp_registry=_Registry(),  # type: ignore[arg-type]
        capability_index=index,
        tool_executor=SimpleNamespace(),  # type: ignore[arg-type]
        argument_builder=SimpleNamespace(),  # type: ignore[arg-type]
        mcp_tool_call_repository=None,
        agent_role="researcher",
    )
    candidates = await _read_only_candidates(deps, user_id=None)
    refs = {candidate.ref for candidate in candidates}
    assert "platform.read_attachment" in refs
    assert "edms.create_document" not in refs


def test_final_observation_prefers_the_file_read() -> None:
    search = LoopObservation(
        server="edms",
        tool="search_documents",
        ok=True,
        text="hit",
        outcome=MCPToolCallOutcome(),
    )
    read = LoopObservation(
        server="platform",
        tool="read_attachment",
        ok=True,
        text=_BODY,
        outcome=MCPToolCallOutcome(),
    )
    failed = LoopObservation(
        server="platform",
        tool="read_attachment",
        ok=False,
        text="error",
        outcome=MCPToolCallOutcome(is_error=True),
    )
    assert _final_observation((search, read)) is read
    assert _final_observation((search,)) is search
    assert _final_observation((failed,)) is None
    assert _final_observation(()) is None


def test_step_wire_rejects_unknown_keys() -> None:
    from palatium_ai.domain.mcp.bounded_selection import BoundedStepWire

    with pytest.raises(ValueError, match="extra"):
        BoundedStepWire.model_validate({"unexpected": "x"})
