"""Researcher empty MCP → adaptive degrade / clarify / flag-off stub."""

from __future__ import annotations

import json

from uuid import uuid4

import pytest

from palatium_ai.application.agents.evals.cassette import (
    _packet_from_raw,
    _ResearcherEvalMcpRegistry,
    load_cassette_response,
)
from palatium_ai.application.agents.evals.static_llm import SequentialStaticLLMPort
from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.agents.researcher import RESEARCHER_CONFIG, ResearcherAgent
from palatium_ai.application.orchestration.agent_bridge import researcher_to_agent_input
from palatium_ai.domain.agents.researcher import (
    GROUNDING_REQUIRED_EMPTY,
    GROUNDING_REQUIRED_EMPTY_CORPUS,
    MCP_EMPTY_CORPUS_RESULT,
    MCP_EMPTY_RESULT,
    ResearcherInput,
    ResearcherOutput,
    ResearcherTaskResult,
)
from palatium_ai.domain.mcp.models import MCPToolCall, MCPToolResult


class _EmptyRegistry(_ResearcherEvalMcpRegistry):
    async def call_tool(
        self,
        server_name: str,
        tool_call: MCPToolCall,
        *,
        allow_unpinned: bool = False,
    ) -> MCPToolResult:
        _ = allow_unpinned
        self.calls.append((server_name, tool_call))
        return MCPToolResult(
            content=[{"type": "text", "text": json.dumps({"hit_count": 0, "hits": []})}],
            is_error=False,
        )


def _packet(task_id: str, *, grounding: str, user_text: str):
    return _packet_from_raw(
        {
            "user_text": user_text,
            "task_kind": "knowledge_request",
            "route": "researcher",
            "requires_mcp": False,
            "requires_tool_call": True,
            "selected_strategy": "retrieve_then_reason",
            "server_name": "platform",
            "tool_name": "search_knowledge",
            "grounding": grounding,
        },
        task_id,
    )


@pytest.mark.asyncio()
async def test_optional_empty_degrades_to_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ADAPTIVE_GROUNDING_ENABLED", "true")
    monkeypatch.setenv("ADAPTIVE_GROUNDING_ROLLOUT_PCT", "100")
    from palatium_ai.core.config import get_settings

    get_settings.cache_clear()
    try:
        task_id = str(uuid4())
        degrade = json.dumps(
            {
                "summary": "Сравнение без корпуса: opex vs capex.",
                "confidence": 0.85,
                "sources_used": ["llm_ungrounded"],
            },
            ensure_ascii=False,
        )
        llm = SequentialStaticLLMPort(
            [load_cassette_response("researcher/search_knowledge_args.json"), degrade],
        )
        harness = Harness(llm=llm)
        agent = ResearcherAgent(harness, RESEARCHER_CONFIG, llm, mcp_registry=_EmptyRegistry())
        output = await harness.execute_with_guardrails(
            agent,
            researcher_to_agent_input(
                ResearcherInput(
                    task_id=task_id,
                    context_packet=_packet(
                        task_id,
                        grounding="optional",
                        user_text="сравни облако и on-prem",
                    ),
                ),
                trace_id="ag-opt",
                thread_id="ag-opt",
                user_id="eval-user",
            ),
        )
        assert output.error_message != MCP_EMPTY_RESULT
        assert isinstance(output.output, ResearcherOutput)
        assert output.output.grounding_degraded is True
        assert "opex" in output.output.summary.lower() or "сравнен" in output.output.summary.lower()
        assert len(llm.calls) == 2
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio()
async def test_required_empty_clarifies_with_query(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ADAPTIVE_GROUNDING_ENABLED", "true")
    monkeypatch.setenv("ADAPTIVE_GROUNDING_ROLLOUT_PCT", "100")
    from palatium_ai.core.config import get_settings

    get_settings.cache_clear()
    try:
        task_id = str(uuid4())
        ask = "что в моём загруженном файле отчёт.docx?"
        llm = SequentialStaticLLMPort(
            [load_cassette_response("researcher/search_knowledge_args.json")],
        )
        harness = Harness(llm=llm)
        agent = ResearcherAgent(harness, RESEARCHER_CONFIG, llm, mcp_registry=_EmptyRegistry())
        output = await harness.execute_with_guardrails(
            agent,
            researcher_to_agent_input(
                ResearcherInput(
                    task_id=task_id,
                    context_packet=_packet(task_id, grounding="required", user_text=ask),
                ),
                trace_id="ag-req",
                thread_id="ag-req",
                user_id="eval-user",
            ),
        )
        assert output.error_message == GROUNDING_REQUIRED_EMPTY
        assert isinstance(output.output, ResearcherOutput)
        assert output.output.cannot_answer_without_source is True
        assert "отчёт.docx" in output.output.summary or "файле" in output.output.summary
        assert "По запросу" in output.output.summary
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio()
async def test_flag_off_logs_fallback_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify researcher.grounding_stub emits fallback_disabled when adaptive OFF."""
    monkeypatch.setenv("ADAPTIVE_GROUNDING_ENABLED", "false")
    from unittest.mock import MagicMock, patch

    from palatium_ai.core.config import get_settings

    get_settings.cache_clear()
    try:
        task_id = str(uuid4())
        soft = json.dumps(
            {
                "summary": "По запросу ничего не найдено.",
                "confidence": 0.0,
                "sources_used": [],
            },
            ensure_ascii=False,
        )
        llm = SequentialStaticLLMPort(
            [load_cassette_response("researcher/search_knowledge_args.json"), soft],
        )
        harness = Harness(llm=llm)
        agent = ResearcherAgent(harness, RESEARCHER_CONFIG, llm, mcp_registry=_EmptyRegistry())
        mock_log = MagicMock()
        with patch("palatium_ai.application.agents.researcher.agent.logger", mock_log):
            output = await harness.execute_with_guardrails(
                agent,
                researcher_to_agent_input(
                    ResearcherInput(
                        task_id=task_id,
                        context_packet=_packet(
                            task_id,
                            grounding="optional",
                            user_text="сравни облако и коробку",
                        ),
                    ),
                    trace_id="ag-off",
                    thread_id="ag-off",
                    user_id="eval-user",
                ),
            )
        warning_calls = [c for c in mock_log.warning.call_args_list if c.args and c.args[0] == "researcher.grounding_stub"]
        assert warning_calls, "expected researcher.grounding_stub warning when flag OFF"
        assert warning_calls[0].kwargs.get("fallback_disabled") is True
        assert output.error_message == MCP_EMPTY_RESULT or (isinstance(output.output, ResearcherOutput) and output.output.summary)
    finally:
        get_settings.cache_clear()


class _EmptyCorpusRegistry(_EmptyRegistry):
    """search_knowledge: zero hits *and* the scope holds no documents (EXISTS=false)."""

    async def call_tool(
        self,
        server_name: str,
        tool_call: MCPToolCall,
        *,
        allow_unpinned: bool = False,
    ) -> MCPToolResult:
        _ = allow_unpinned
        self.calls.append((server_name, tool_call))
        return MCPToolResult(
            content=[{"type": "text", "text": json.dumps({"hit_count": 0, "hits": [], "corpus_documents": False})}],
            is_error=False,
        )


@pytest.mark.asyncio()
async def test_required_empty_corpus_says_nothing_is_loaded(monkeypatch: pytest.MonkeyPatch) -> None:
    """Plan 4: zero hits over an empty scope asks for a document, not a rephrase."""
    monkeypatch.setenv("ADAPTIVE_GROUNDING_ENABLED", "true")
    monkeypatch.setenv("ADAPTIVE_GROUNDING_ROLLOUT_PCT", "100")
    from palatium_ai.core.config import get_settings
    from palatium_ai.core.observability.metrics import agent_metrics

    get_settings.cache_clear()
    before_metric = agent_metrics.grounding_empty_corpus_count(grounding="required", outcome="clarify")
    try:
        task_id = str(uuid4())
        llm = SequentialStaticLLMPort([load_cassette_response("researcher/search_knowledge_args.json")])
        harness = Harness(llm=llm)
        agent = ResearcherAgent(harness, RESEARCHER_CONFIG, llm, mcp_registry=_EmptyCorpusRegistry())
        output = await harness.execute_with_guardrails(
            agent,
            researcher_to_agent_input(
                ResearcherInput(
                    task_id=task_id,
                    context_packet=_packet(
                        task_id,
                        grounding="required",
                        user_text="что сказано в регламенте отпусков?",
                    ),
                ),
                trace_id="ag-corpus",
                thread_id="ag-corpus",
                user_id="eval-user",
            ),
        )
        assert output.error_message == GROUNDING_REQUIRED_EMPTY_CORPUS
        assert isinstance(output.output, ResearcherOutput)
        assert output.output.cannot_answer_without_source is True
        summary = output.output.summary
        # Non-empty prose: an accepted outcome must still say something (never a blank card).
        assert summary.strip()
        assert "ни одного документа" in summary
        assert "Загрузите документ" in summary
        assert "нет данных в доступных источниках" not in summary
        # No scope identifier, tool name or payload field may leak into the answer body.
        for forbidden in (
            "corpus_documents",
            "hit_count",
            "user_id",
            "thread_id",
            "project_id",
            "document_id",
            "source_document_id",
            "search_knowledge",
        ):
            assert forbidden not in summary
        # Frequency metric: the accepted required+clarify outcome is counted.
        assert agent_metrics.grounding_empty_corpus_count(grounding="required", outcome="clarify") == before_metric + 1
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio()
async def test_optional_empty_corpus_degrades_without_clarification(monkeypatch: pytest.MonkeyPatch) -> None:
    """`grounding=optional` on an empty scope must not interrogate the user (no clarify)."""
    monkeypatch.setenv("ADAPTIVE_GROUNDING_ENABLED", "true")
    monkeypatch.setenv("ADAPTIVE_GROUNDING_ROLLOUT_PCT", "100")
    from palatium_ai.core.config import get_settings
    from palatium_ai.core.observability.metrics import agent_metrics

    get_settings.cache_clear()
    before_metric = agent_metrics.grounding_empty_corpus_count(grounding="optional", outcome="degrade_reason")
    try:
        task_id = str(uuid4())
        degrade = json.dumps(
            {
                "summary": "Отвечу из общих знаний: сравнение opex и capex.",
                "confidence": 0.8,
                "sources_used": ["llm_ungrounded"],
            },
            ensure_ascii=False,
        )
        llm = SequentialStaticLLMPort(
            [load_cassette_response("researcher/search_knowledge_args.json"), degrade],
        )
        harness = Harness(llm=llm)
        agent = ResearcherAgent(harness, RESEARCHER_CONFIG, llm, mcp_registry=_EmptyCorpusRegistry())
        output = await harness.execute_with_guardrails(
            agent,
            researcher_to_agent_input(
                ResearcherInput(
                    task_id=task_id,
                    context_packet=_packet(task_id, grounding="optional", user_text="сравни opex и capex"),
                ),
                trace_id="ag-opt-corpus",
                thread_id="ag-opt-corpus",
                user_id="eval-user",
            ),
        )
        assert output.error_message != GROUNDING_REQUIRED_EMPTY_CORPUS
        assert isinstance(output.output, ResearcherOutput)
        assert output.output.cannot_answer_without_source is False
        assert output.output.grounding_degraded is True
        assert "ни одного документа" not in output.output.summary
        assert agent_metrics.grounding_empty_corpus_count(grounding="optional", outcome="degrade_reason") == before_metric + 1
    finally:
        get_settings.cache_clear()


def test_bridge_keeps_the_empty_corpus_kind() -> None:
    """The flag must survive the AgentOutput → ResearcherTaskResult mapping."""
    from palatium_ai.application.agents.researcher.outcomes import required_empty_clarification_output
    from palatium_ai.application.orchestration.agent_bridge import researcher_output_to_task_result

    output = required_empty_clarification_output(
        uuid4(),
        question="В базе знаний пока нет ни одного документа.",
        error=GROUNDING_REQUIRED_EMPTY_CORPUS,
    )
    result = researcher_output_to_task_result(output, task_id=str(uuid4()), agent_role="researcher")
    assert result.empty_corpus is True
    assert result.cannot_answer_without_source is True
    assert result.error == GROUNDING_REQUIRED_EMPTY_CORPUS
    # Accepted outcome, not a failure: partial + authored question (never a blank/error card).
    assert result.status == "partial"
    assert result.output is not None
    assert result.output.summary.strip()


def test_clarification_is_not_recorded_as_a_worker_failure() -> None:
    """An empty scope ends in a rendered question, not in ``terminal_mcp_failure``.

    The old gate listed ``GROUNDING_REQUIRED_EMPTY_CORPUS`` among worker failures, so the
    handoff reason said "failure" for a turn that actually answered with a clarification.
    The graph already routes ``requires_clarification`` first; the gate must agree.
    """
    from typing import Any

    from palatium_ai.application.orchestration.nodes import (
        _terminal_mcp_worker_failure,
        route_after_critic,
    )
    from palatium_ai.core.observability.metrics import agent_metrics
    from palatium_ai.core.types.graph_nodes import NODE_CRITIC, NODE_FORMATTER

    def _state(*, requires_clarification: bool, error: str | None) -> dict[str, Any]:
        return {
            "requires_clarification": requires_clarification,
            "execution": ResearcherTaskResult(
                task_id=str(uuid4()),
                agent_role="researcher",
                status="partial",
                confidence=0.0,
                error=error,
                cannot_answer_without_source=requires_clarification,
                empty_corpus=error == GROUNDING_REQUIRED_EMPTY_CORPUS,
            ),
        }

    clarify = _state(requires_clarification=True, error=GROUNDING_REQUIRED_EMPTY_CORPUS)
    assert _terminal_mcp_worker_failure(clarify) is False

    before = agent_metrics.agent_handoff_count(
        from_node=NODE_CRITIC,
        to_node=NODE_FORMATTER,
        reason="requires_clarification",
    )
    failure_before = agent_metrics.agent_handoff_count(
        from_node=NODE_CRITIC,
        to_node=NODE_FORMATTER,
        reason="terminal_mcp_failure",
    )
    assert route_after_critic(clarify) == NODE_FORMATTER  # type: ignore[arg-type]
    assert (
        agent_metrics.agent_handoff_count(
            from_node=NODE_CRITIC,
            to_node=NODE_FORMATTER,
            reason="requires_clarification",
        )
        == before + 1
    )
    assert (
        agent_metrics.agent_handoff_count(
            from_node=NODE_CRITIC,
            to_node=NODE_FORMATTER,
            reason="terminal_mcp_failure",
        )
        == failure_before
    ), "a clarification must not be counted as a terminal worker failure"

    # Flag-off stub (no question was authored) stays terminal: a retry cannot fill the scope.
    assert _terminal_mcp_worker_failure(_state(requires_clarification=False, error=MCP_EMPTY_CORPUS_RESULT)) is True
    assert _terminal_mcp_worker_failure(_state(requires_clarification=False, error="llm_timeout")) is False
    assert _terminal_mcp_worker_failure({}) is False
