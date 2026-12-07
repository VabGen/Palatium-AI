# tests/unit/test_context_weaver.py

"""Тесты для ContextWeaver foundation."""

from __future__ import annotations

import pytest

from palatium_ai.domain.agents.context_weaver import ContextWeaverInput
from tests.conftest import FakeMCPRegistry, run_context_weaver


@pytest.mark.asyncio()
async def test_context_weaver_returns_context_packet_and_execution_bundle() -> None:
    """ContextWeaver должен отдавать нормализованный packet и bundle."""
    task_input = ContextWeaverInput(
        task_id="ctx-1",
        user_text="Find the contract in EDMS",
        task_kind="tool_execution",
        route="researcher",
        route_plan="Resolve capability and call the matching MCP tool.",
        requires_mcp=True,
        candidate_capabilities=("search",),
    )

    result = await run_context_weaver(task_input, mcp_registry=FakeMCPRegistry())

    assert result.output is not None
    assert result.output.context_packet.task_id == "ctx-1"
    assert result.output.context_packet.execution_plan.strategy == "direct_tool_call"
    assert result.output.execution_bundle.selected_strategy == "direct_tool_call"
    assert result.output.execution_bundle.requires_tool_call is True
    assert result.output.execution_bundle.steps[0].tool_name == "search_documents"


@pytest.mark.asyncio()
@pytest.mark.parametrize("source", ("edms_corpus", "thread_attachments", "knowledge_corpus", "none"))
async def test_context_weaver_keeps_the_answer_source_continuity_resolved(source: str) -> None:
    """ADR-0032: the packet carries Continuity's world, not a re-derived default.

    The bridge used to drop ``answer_source`` and the decoder never read it, so every
    packet said ``none``. A SED ask («кто я в СЭД и мои роли») then failed to bind an EDMS
    tool and fell back to ``platform.search_knowledge`` → 0 tool calls (live S27).
    """
    task_input = ContextWeaverInput(
        task_id="ctx-src",
        user_text="Кто я в СЭД и какие у меня роли?",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="Bind the SED self card.",
        requires_mcp=True,
        candidate_capabilities=("retrieve",),
        answer_source=source,  # type: ignore[arg-type]  # parametrised over the closed set
    )

    result = await run_context_weaver(task_input, mcp_registry=FakeMCPRegistry())

    assert result.output is not None
    assert result.output.context_packet.answer_source == source
