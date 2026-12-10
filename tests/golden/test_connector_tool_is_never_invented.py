"""Golden: коннектор без связи не вызывается и не описывается выдуманным результатом.

Почему этот файл существует (ADR-0043 S4.4). Дефект, который он закрывает, — не «ошибка
в ответе», а подмена состояния возможностью: у пользователя нет связи с Gmail, а агент
либо «находит» письма, которых не читал, либо получает устаревший план из checkpoint и
вызывает инструмент, который уже не авторизуется. Обе ветки — ложь о факте.

Три утверждения ниже и есть контракт:

1. набор инструментов строится по ``user_id`` сессии — у ``bob`` инструментов Gmail нет
   в индексе возможностей, у ``alice`` есть;
2. вызов по плану (в том числе восстановленному из прошлого хода) перепроверяет связь и
   без неё не доходит до транспорта;
3. ответ на отказ — шаблон каталога («не подключено» / «переподключите»), а не проза
   модели: выдумать письмо или событие в этом ответе нечего.

Ни один шаг не вызывает модель — это проверки состояния и детерминированного текста,
поэтому они идут в CI на каждый push.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID

import pytest

from palatium_ai.application.agents.formatter.messages import localized_message
from palatium_ai.application.agents.researcher.config import RESEARCHER_CONFIG
from palatium_ai.application.agents.researcher.mcp_path import McpPathDeps, execute_mcp_capability
from palatium_ai.application.orchestration.nodes import _mcp_failure_formatter_result
from palatium_ai.application.services.connector_tool_access import ConnectorToolAccessService
from palatium_ai.application.services.mcp_capabilities import MCPCapabilityIndex
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.contracts import AgentContext
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.agents.messages import AgentOutput
from palatium_ai.domain.agents.researcher import ResearcherInput, ResearcherTaskResult
from palatium_ai.domain.integrations import PluginConnection
from palatium_ai.domain.integrations.tool_access import CONNECTOR_EXPIRED, CONNECTOR_NOT_CONNECTED
from palatium_ai.domain.mcp.models import MCPToolCall, MCPToolDescriptor, MCPToolResult, MCPToolSummary, ToolExecutionPlan

_TASK_UUID = UUID("cccccccc-dddd-4eee-8fff-000000000000")
_NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
_SERVERS = frozenset({"gmail", "calendar", "drive", "outlook", "email"})
_PROVIDERS = frozenset({"google", "microsoft"})


class _Store:
    def __init__(self, by_user: dict[str, tuple[PluginConnection, ...]]) -> None:
        self._by_user = by_user

    async def list_connections(self, *, user_id: str) -> tuple[PluginConnection, ...]:
        return self._by_user.get(user_id, ())


class _Registry:
    """Gmail и EDMS в инвентаре; транспорт считает вызовы."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def list_servers(self) -> list[str]:
        return ["gmail", "edms"]

    async def list_tool_summaries(self, server_name: str) -> list[MCPToolSummary]:
        tools = {"gmail": ("search_messages", "send_email"), "edms": ("search_documents",)}
        return [MCPToolSummary(name=name, description="read and send mail") for name in tools[server_name]]

    async def get_tool(self, server_name: str, tool_name: str) -> MCPToolDescriptor | None:
        self.calls.append(f"get_tool:{server_name}.{tool_name}")
        return MCPToolDescriptor(name=tool_name, input_schema={"type": "object", "properties": {}})

    async def call_tool(
        self,
        server_name: str,
        tool_call: MCPToolCall,
        *,
        allow_unpinned: bool = False,
    ) -> MCPToolResult:
        _ = allow_unpinned
        self.calls.append(f"call:{server_name}.{tool_call.name}")
        return MCPToolResult(content=[], is_error=False)


def _link(plugin_id: str, status: str) -> PluginConnection:
    return PluginConnection(
        plugin_id=plugin_id,
        status=status,  # type: ignore[arg-type]  # тест называет литералы по имени
        connected_at=_NOW,
        scopes=("scope.read",),
        secret_ref=f"connector:{plugin_id}",
    )


def _access() -> ConnectorToolAccessService:
    return ConnectorToolAccessService(
        connections=_Store({"alice": (_link("gmail", "connected"),)}),
        connector_servers=lambda: _SERVERS,
        oauth_providers=lambda: _PROVIDERS,
        now=lambda: _NOW,
    )


def _plan_input(
    *,
    server_name: str = "gmail",
    tool_name: str = "send_email",
    user_text: str = "отправь письмо коллеге о встрече",
) -> ResearcherInput:
    packet = ContextPacket(
        task_id="t-golden-connector",
        user_text=user_text,
        task_kind="tool_execution",
        route="researcher",
        route_plan="execute the connector tool named by the plan",
        requires_mcp=True,
        candidate_capabilities=("email",),
        response_shape="auto",
        execution_plan=ToolExecutionPlan(
            strategy="direct_tool_call",
            capability="email",
            server_name=server_name,
            tool_name=tool_name,
            requires_tool_call=True,
            rationale="golden S4.4",
        ),
        context_summary="connector tool",
    )
    return ResearcherInput(task_id="t-golden-connector", context_packet=packet)


def _deps(registry: _Registry) -> McpPathDeps:
    return McpPathDeps(
        config=RESEARCHER_CONFIG,
        harness=SimpleNamespace(),  # type: ignore[arg-type]
        mcp_registry=registry,  # type: ignore[arg-type]
        capability_index=MCPCapabilityIndex(registry),  # type: ignore[arg-type]
        tool_executor=SimpleNamespace(),  # type: ignore[arg-type]
        argument_builder=SimpleNamespace(),  # type: ignore[arg-type]
        mcp_tool_call_repository=None,
        agent_role="researcher",
        connector_access=_access(),
    )


@pytest.mark.asyncio()
async def test_user_without_a_link_does_not_get_gmail_tools() -> None:
    index = MCPCapabilityIndex(_Registry())  # type: ignore[arg-type]
    alice = await index.discover(allowed_servers=frozenset({"gmail"}))
    bob = await index.discover(allowed_servers=frozenset())

    assert {binding.server_name for binding in alice} == {"gmail", "edms"}
    assert {binding.server_name for binding in bob} == {"edms"}


@pytest.mark.asyncio()
async def test_unconnected_user_cannot_execute_a_plan_built_while_connected() -> None:
    """План мог прийти из прошлого хода: связь проверяется заново, до транспорта."""
    registry = _Registry()
    output = await execute_mcp_capability(
        _deps(registry),
        _plan_input(),
        AgentContext(thread_id="thread-golden", user_id="bob", org_id="org-golden"),
        _TASK_UUID,
    )

    assert isinstance(output, AgentOutput)
    assert output.error_message == CONNECTOR_NOT_CONNECTED
    assert registry.calls == []


@pytest.mark.asyncio()
async def test_expired_user_gets_reconnect_refusal_not_a_tool_call() -> None:
    registry = _Registry()
    deps = _deps(registry)
    expired = ConnectorToolAccessService(
        connections=_Store({"alice": (_link("gmail", "expired"),)}),
        connector_servers=lambda: _SERVERS,
        oauth_providers=lambda: _PROVIDERS,
        now=lambda: _NOW,
    )

    output = await execute_mcp_capability(
        replace(deps, connector_access=expired),
        _plan_input(),
        AgentContext(thread_id="thread-golden", user_id="alice", org_id="org-golden"),
        _TASK_UUID,
    )

    assert isinstance(output, AgentOutput)
    assert output.error_message == CONNECTOR_EXPIRED
    assert registry.calls == []


def _blocked_state(reason: str) -> dict[str, object]:
    return {
        "task_id": "t-golden-connector",
        "user_text": "отправь письмо коллеге о встрече",
        "response_locale": "ru-RU",
        "classification": IntentTaskResult(
            task_id="t-golden-connector",
            agent_role="intent_classifier",
            status="success",
            confidence=0.9,
            output=IntentClassifierOutput(
                task_kind="tool_execution",
                requires_mcp=True,
                candidate_capabilities=("email",),
                confidence=0.9,
                reasoning="connector send",
            ),
        ),
        "execution": ResearcherTaskResult(
            task_id="t-golden-connector",
            agent_role="researcher",
            status="failure",
            confidence=0.0,
            requires_review=False,
            output=None,
            error=reason,
        ),
    }


@pytest.mark.parametrize("reason", (CONNECTOR_NOT_CONNECTED, CONNECTOR_EXPIRED))
def test_the_answer_is_catalog_copy_not_model_prose(reason: str) -> None:
    rendered = _mcp_failure_formatter_result(_blocked_state(reason))  # type: ignore[arg-type]

    assert rendered is not None
    _state, result = rendered
    assert result.output is not None
    assert result.output.plain_text() == localized_message("ru-RU", reason)
    assert result.error == reason
