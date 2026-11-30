# tests/contract/test_intent_degraded_turn_has_no_side_effects.py

"""T-D9a: a degraded Intent turn answers, and it touches nothing on the way.

The degraded label is ``knowledge_request`` with ``requires_mcp=False``,
``grounding=optional`` and no mutation axes (055 / MASTER_PLAN §3.2.6 п.6). That is a
*permission to answer*, not a licence to act: the turn must not visit
``memory_mutation``, must never stage a save/forget through ``MemoryMutationGate``, and
must not call a single MCP tool. It also keeps ``status="failure"`` and
``requires_review=True`` — the failure stays visible for audit, only the canned
clarification question is gone.

Both halves are pinned: the axes at the node (the actual degraded output), and the side
effects at the graph (a gate wired into the topology, so "not reached" is a real route
outcome rather than an absent edge).
"""

from __future__ import annotations

import json

from collections.abc import Iterable

import pytest

from structlog.testing import capture_logs

from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.agents.intent_classifier import INTENT_CLASSIFIER_CONFIG, IntentClassifierAgent
from palatium_ai.application.orchestration import nodes
from palatium_ai.application.orchestration.agent_registry import GraphAgents
from palatium_ai.application.orchestration.graph import build_agent_graph
from palatium_ai.application.services.intent_service import IntentService
from palatium_ai.application.services.memory_mutation import MemoryMutationGate
from palatium_ai.domain.ports.mcp import MCPToolCall
from tests.conftest import (
    FakeDialogTurnStore,
    FakeLLMPort,
    make_analyst_agent,
    make_coder_agent,
    make_continuation_agent,
    make_critic_agent,
    make_formatter_agent,
    make_graph_checkpointer,
    make_memory_hitl_stack,
    make_researcher_agent,
    make_supervisor_agent,
    make_weaving_agent,
)

_USER = "user-degraded"
_ORG = "org-degraded"
_INVALID = "не json"
_TEXT = "Ответ без классификации."


def _formatter_json(text: str) -> str:
    return json.dumps(
        {
            "schema_version": 1,
            "locale": "ru-RU",
            "title": None,
            "blocks": [{"type": "paragraph", "text": text}],
            "actions": [],
            "meta": {"confidence": 0.9, "requires_review": False, "source_refs": []},
        }
    )


class _RecordingRegistry:
    """MCP registry that must never be asked to call a tool on a degraded turn."""

    def __init__(self) -> None:
        self.tool_calls: list[str] = []
        self.discovery_calls = 0

    def list_servers(self) -> list[str]:
        return ["platform"]

    async def list_tools(self, server_name: str) -> list[object]:
        self.discovery_calls += 1
        return []

    async def list_tool_summaries(self, server_name: str) -> list[object]:
        self.discovery_calls += 1
        return []

    async def get_tool(self, server_name: str, tool_name: str) -> object:
        return None

    async def call_tool(self, server_name: str, tool_call: MCPToolCall, *, allow_unpinned: bool = False) -> object:
        self.tool_calls.append(f"{server_name}:{tool_call.name}")
        msg = "a degraded turn must not call an MCP tool"
        raise AssertionError(msg)


class _FakeSessionService:
    async def touch_session(self, **_kwargs: object) -> None:
        return None

    async def assert_thread_access(self, **_kwargs: object) -> None:
        return None

    async def get_session(self, **_kwargs: object) -> object:
        return None


def _state() -> dict[str, object]:
    return {
        "task_id": "task-degraded",
        "thread_id": "thread-degraded",
        "user_text": "сравни условия двух договоров",
        "response_locale": "ru-RU",
    }


@pytest.mark.asyncio()
async def test_the_degraded_output_carries_the_answer_axes_and_keeps_the_failure() -> None:
    harness = Harness(llm=FakeLLMPort(_INVALID))
    agent = IntentClassifierAgent(harness, INTENT_CLASSIFIER_CONFIG)  # type: ignore[arg-type]

    updated = await nodes.intent_classifier_node(_state(), agent, harness)

    classification = updated["classification"]
    assert classification is not None
    assert classification.status == "failure", "the failure stays visible for audit"
    assert classification.requires_review is True

    output = classification.output
    assert output is not None
    assert output.task_kind == "knowledge_request"
    assert output.requires_mcp is False
    assert output.grounding == "optional", "never claim a document was read"
    assert output.memory_mutation == "none", "a broken label may not authorise a mutation"
    assert output.file_reference == "none"
    assert nodes.route_after_intent(_state()) != nodes.GRAPH_NODE_MEMORY_MUTATION


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_degraded_turn_stages_no_mutation_and_calls_no_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The gate is *wired* — so this is a routing assertion, not a missing edge."""
    registry = _RecordingRegistry()
    save, forget, port, hitl, _handler = make_memory_hitl_stack()
    gate = MemoryMutationGate(save_service=save, forget_service=forget, memory_port=port)  # type: ignore[arg-type]
    staged: list[str] = []

    async def _record_handle(**kwargs: object) -> object:
        staged.append(str(kwargs.get("kind")))
        msg = "a degraded turn must never stage a memory mutation"
        raise AssertionError(msg)

    monkeypatch.setattr(gate, "handle", _record_handle)

    graph_harness = Harness(llm=FakeLLMPort("{}"))
    graph = build_agent_graph(
        GraphAgents(
            continuation_agent=make_continuation_agent(harness=graph_harness),
            intent_agent=IntentClassifierAgent(Harness(llm=FakeLLMPort(_INVALID)), INTENT_CLASSIFIER_CONFIG),  # type: ignore[arg-type]
            supervisor_agent=make_supervisor_agent(graph_harness),
            weaving_agent=make_weaving_agent(harness=graph_harness),
            researcher_agent=make_researcher_agent(FakeLLMPort("{}"), registry, harness=graph_harness),  # type: ignore[arg-type]
            coder_agent=make_coder_agent(harness=graph_harness),
            analyst_agent=make_analyst_agent(harness=graph_harness),
            critic_agent=make_critic_agent(FakeLLMPort("{}")),
            formatter_agent=make_formatter_agent(FakeLLMPort(_formatter_json(_TEXT))),
            memory_mutation_gate=gate,
        ),
        harness=graph_harness,
        checkpointer=make_graph_checkpointer(),
    )
    service = IntentService(
        graph,  # type: ignore[arg-type]
        session_service=_FakeSessionService(),  # type: ignore[arg-type]
        hitl_service=hitl,  # type: ignore[arg-type]
        memory_port=port,  # type: ignore[arg-type]
        dialog_turn_store=FakeDialogTurnStore(),  # type: ignore[arg-type]
    )

    with capture_logs() as logs:
        await service.process(
            text="сравни условия двух договоров",
            thread_id="thread-degraded",
            task_id="task-degraded",
            user_id=_USER,
            org_id=_ORG,
        )

    assert staged == [], "MemoryMutationGate.handle must not be reached"
    assert registry.tool_calls == [], "no MCP tool call"
    assert registry.discovery_calls == 0, "requires_mcp=False forbids even discovery"
    assert _events(logs) == [], "no mutation was staged anywhere in the turn"


def _events(logs: Iterable[dict[str, object]]) -> list[str]:
    return [str(entry.get("event")) for entry in logs if entry.get("event") == "memory_mutation_staged"]
