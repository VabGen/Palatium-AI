# tests/integration/test_turn_state_checkpoint_scope.py

"""Scope of the LangGraph checkpointer for ``TurnState`` — measured, not assumed (SPEC-002 §12 п.1).

SPEC-002 §12 п.1 left one question open: is ``AgentState`` (the Postgres checkpointer) enough for
``active_document_id`` and ``requirements[]``, or does the turn need a narrow durable repository?
The recorded criterion was an integration resume-roundtrip on a real checkpointer. These tests are
that measurement, on a real ``MemorySaver`` with the platform serde (same serializer as Postgres).

Two facts are pinned, and they point in *different* directions:

1. **Within one turn** the checkpoint does hold the state, including across
   ``interrupt`` → ``Command(resume=…)``. That is why a resumed HITL turn keeps its document.
2. **Across turns it does not.** ``build_graph_run_config`` keys the checkpoint by
   ``{thread_id}:{task_id}`` (``application/orchestration/run_config.py``) precisely so a new turn
   does not inherit stale channels (``execution``, ``formatted``). A follow-up therefore reads a
   fresh, empty checkpoint thread.

Consequence (the answer to §12 п.1): the checkpointer is the right owner *inside* a turn and the
wrong owner for cross-turn stickiness, which is already carried durably by
``sessions.context["pending_attachment_ids"]``. Wiring ``TurnState`` into ``AgentGraphState`` would
add a channel nothing reads, so it is not wired — this test exists so the next attempt starts from
the measurement instead of from the premise.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

import pytest

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from palatium_ai.application.orchestration.run_config import build_graph_run_config
from tests.conftest import make_graph_checkpointer

if TYPE_CHECKING:
    from langgraph.graph.state import CompiledStateGraph


class _ScopeState(TypedDict, total=False):
    text: str
    turn_state: dict[str, object]


def _echo(state: _ScopeState) -> dict[str, object]:
    return {"text": (state.get("text") or "") + "|echo"}


def _pause(state: _ScopeState) -> dict[str, object]:
    answer = interrupt({"question": "approve?"})
    return {"text": (state.get("text") or "") + f"|{answer}"}


def _graph() -> CompiledStateGraph[_ScopeState]:
    builder: StateGraph[_ScopeState] = StateGraph(_ScopeState)
    builder.add_node("echo", _echo)
    builder.add_node("pause", _pause)
    builder.add_edge(START, "echo")
    builder.add_edge("echo", "pause")
    builder.add_edge("pause", END)
    return builder.compile(checkpointer=make_graph_checkpointer())


def _state(*, document_id: str, version: int = 0) -> dict[str, object]:
    return {
        "active_document_id": document_id,
        "resolved_attachments": [document_id],
        "requirements": [],
        "version": version,
    }


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_turn_state_survives_interrupt_and_resume_inside_one_turn() -> None:
    """The resume-roundtrip criterion from SPEC-002 §12 п.1: green on a real checkpointer."""
    graph = _graph()
    config = build_graph_run_config(thread_id="thread-scope", task_id="turn-1")

    await graph.ainvoke({"text": "start", "turn_state": _state(document_id="doc-A")}, config=config)
    paused = await graph.aget_state(config)
    assert paused.next, "the graph must be paused for the resume half of the test to mean anything"
    assert paused.values["turn_state"]["active_document_id"] == "doc-A"

    resumed = await graph.ainvoke(Command(resume="yes"), config=config)
    assert resumed["text"].endswith("|yes")
    after = await graph.aget_state(config)
    assert after.values["turn_state"]["active_document_id"] == "doc-A"
    assert after.values["turn_state"]["resolved_attachments"] == ["doc-A"]


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_next_turn_gets_a_fresh_checkpoint_thread() -> None:
    """Cross-turn stickiness is not the checkpointer's job — the run config keys it per turn."""
    graph = _graph()
    first = build_graph_run_config(thread_id="thread-scope", task_id="turn-1")
    second = build_graph_run_config(thread_id="thread-scope", task_id="turn-2")
    assert first["configurable"]["thread_id"] != second["configurable"]["thread_id"]

    await graph.ainvoke({"text": "start", "turn_state": _state(document_id="doc-A")}, config=first)
    await graph.ainvoke(Command(resume="yes"), config=first)

    fresh = await graph.aget_state(second)
    assert "turn_state" not in fresh.values


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_platform_serde_roundtrips_the_channel_payload() -> None:
    """What is stored through the platform serde comes back with the same shape (no silent coercion)."""
    graph = _graph()
    config = build_graph_run_config(thread_id="thread-serde", task_id="turn-1")
    payload = _state(document_id="doc-A", version=3)

    await graph.ainvoke({"text": "go", "turn_state": payload}, config=config)
    await graph.ainvoke(Command(resume="yes"), config=config)

    stored = (await graph.aget_state(config)).values["turn_state"]
    assert stored == payload
