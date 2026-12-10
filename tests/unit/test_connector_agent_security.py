# tests/unit/test_connector_agent_security.py

"""S4.4: агент не вызывает коннектор без связи и без подтверждения (ADR-0043).

Тесты держат три границы, каждая из которых раньше была догадкой:

* **исполнение** — ``execute_mcp_capability`` перепроверяет связь *перед* вызовом.
  План мог быть построен в прошлом ходе (или восстановлен из checkpoint), поэтому
  фильтра на этапе выбора недостаточно: без этой проверки повтор вызвал бы инструмент
  по устаревшему «разрешённому» плану;
* **HITL** — чтение из коннектора идёт без карточки, запись (``send``/``create``/
  ``delete``/незнакомое имя) без явного «подтверждаю» не выполняется;
* **секреты** — токен не попадает ни в карточку подтверждения, ни в текст отказа,
  ни в строку, которую увидит модель.

Хранилище связей здесь настоящее (``ConnectorToolAccessService``), фейк только на
транспорте MCP: так тест доказывает именно то, что ``user_id`` из сессии решает доступ.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING
from uuid import UUID

import pytest

from palatium_ai.application.agents.formatter.messages import localized_message
from palatium_ai.application.agents.researcher import mcp_path
from palatium_ai.application.agents.researcher.config import RESEARCHER_CONFIG
from palatium_ai.application.agents.researcher.mcp_path import (
    McpPathDeps,
    ensure_mcp_hitl_approval,
    execute_mcp_capability,
)
from palatium_ai.application.agents.researcher.parsing import mcp_joined_text
from palatium_ai.application.orchestration.nodes import _mcp_failure_formatter_result
from palatium_ai.application.services.connector_tool_access import ConnectorToolAccessService
from palatium_ai.application.services.mcp_capabilities import MCPCapabilityIndex
from palatium_ai.application.tools.mcp import MCPToolCallOutcome
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.contracts import AgentContext
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.agents.messages import AgentOutput
from palatium_ai.domain.agents.researcher import ResearcherInput, ResearcherTaskResult
from palatium_ai.domain.integrations import PluginConnection
from palatium_ai.domain.integrations.tool_access import CONNECTOR_EXPIRED, CONNECTOR_NOT_CONNECTED
from palatium_ai.domain.mcp.models import MCPToolCall, MCPToolDescriptor, MCPToolResult, MCPToolSummary, ToolExecutionPlan

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

_TASK_UUID = UUID("aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")
_NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
_SERVERS = frozenset({"gmail", "calendar", "drive", "outlook", "email"})
_PROVIDERS = frozenset({"google", "microsoft"})
_TOKEN = "abcdefghijklmnopqrstuvwx"
_BEARER = f"Bearer {_TOKEN}"


class _Store:
    """Связи по пользователям: у ``alice`` есть строка, у остальных — нет."""

    def __init__(self, by_user: Mapping[str, Sequence[PluginConnection]] | None = None) -> None:
        self._by_user = dict(by_user or {})
        self.asked_for: list[str] = []

    async def list_connections(self, *, user_id: str) -> tuple[PluginConnection, ...]:
        self.asked_for.append(user_id)
        return tuple(self._by_user.get(user_id, ()))


class _Registry:
    """MCP-транспорт-шпион: любой вызов виден в ``calls``."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def list_servers(self) -> list[str]:
        return []

    async def list_tool_summaries(self, server_name: str) -> list[MCPToolSummary]:
        _ = server_name
        return []

    async def get_tool(self, server_name: str, tool_name: str) -> MCPToolDescriptor | None:
        self.calls.append(f"get_tool:{server_name}.{tool_name}")
        return None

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


def _connection(plugin_id: str, status: str) -> PluginConnection:
    return PluginConnection(
        plugin_id=plugin_id,
        status=status,  # type: ignore[arg-type]  # тест называет литералы по имени
        connected_at=_NOW,
        scopes=("scope.read",),
        secret_ref=f"connector:{plugin_id}",
    )


def _access(by_user: Mapping[str, Sequence[PluginConnection]] | None = None) -> ConnectorToolAccessService:
    return ConnectorToolAccessService(
        connections=_Store(by_user),
        connector_servers=lambda: _SERVERS,
        oauth_providers=lambda: _PROVIDERS,
        now=lambda: _NOW,
    )


def _input(*, server_name: str = "gmail", tool_name: str = "send_email") -> ResearcherInput:
    packet = ContextPacket(
        task_id="t-s44",
        user_text="отправь письмо коллеге о встрече",
        task_kind="tool_execution",
        route="researcher",
        route_plan="call the connector tool the plan named",
        requires_mcp=True,
        candidate_capabilities=("email",),
        response_shape="auto",
        execution_plan=ToolExecutionPlan(
            strategy="direct_tool_call",
            capability="email",
            server_name=server_name,
            tool_name=tool_name,
            requires_tool_call=True,
            rationale="S4.4 connector gate test",
        ),
        context_summary="connector tool",
    )
    return ResearcherInput(task_id="t-s44", context_packet=packet)


def _deps(*, registry: _Registry, access: ConnectorToolAccessService | None = None) -> McpPathDeps:
    return McpPathDeps(
        config=RESEARCHER_CONFIG,
        harness=SimpleNamespace(),  # type: ignore[arg-type]  # транспорт не участвует в этих ветках
        mcp_registry=registry,  # type: ignore[arg-type]
        capability_index=MCPCapabilityIndex(registry),  # type: ignore[arg-type]
        tool_executor=SimpleNamespace(),  # type: ignore[arg-type]
        argument_builder=SimpleNamespace(),  # type: ignore[arg-type]
        mcp_tool_call_repository=None,
        agent_role="researcher",
        connector_access=access,
    )


def _descriptor(tool_name: str) -> MCPToolDescriptor:
    return MCPToolDescriptor(
        name=tool_name,
        description=f"{tool_name} connector tool",
        input_schema={"type": "object", "properties": {}},
    )


def _context(user_id: str) -> AgentContext:
    return AgentContext(thread_id="thread-s44", user_id=user_id, org_id="org-s44")


# ── исполнение: связь перепроверяется перед вызовом ────────────────────────────


@pytest.mark.asyncio()
async def test_unconnected_session_user_cannot_execute_the_connector_tool() -> None:
    registry = _Registry()
    access = _access({"alice": [_connection("gmail", "connected")]})

    output = await execute_mcp_capability(
        _deps(registry=registry, access=access),
        _input(),
        _context("bob"),
        _TASK_UUID,
    )

    assert isinstance(output, AgentOutput)
    assert output.status == "failure"
    assert output.error_message == CONNECTOR_NOT_CONNECTED
    assert registry.calls == []


@pytest.mark.asyncio()
async def test_expired_session_user_is_told_to_reconnect_and_the_tool_is_not_called() -> None:
    registry = _Registry()
    access = _access({"alice": [_connection("gmail", "expired")]})

    output = await execute_mcp_capability(
        _deps(registry=registry, access=access),
        _input(),
        _context("alice"),
        _TASK_UUID,
    )

    assert isinstance(output, AgentOutput)
    assert output.error_message == CONNECTOR_EXPIRED
    assert registry.calls == []


@pytest.mark.asyncio()
async def test_connected_session_user_passes_the_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Связь есть — коннектор не блокируется: ход идёт дальше по обычному пути."""
    registry = _Registry()
    access = _access({"alice": [_connection("gmail", "connected")]})

    async def _no_descriptor(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(mcp_path, "fetch_mcp_descriptor", _no_descriptor)

    output = await execute_mcp_capability(
        _deps(registry=registry, access=access),
        _input(),
        _context("alice"),
        _TASK_UUID,
    )

    assert output is None
    assert registry.calls == []


# ── HITL: чтение без карточки, запись только с подтверждением ──────────────────


def _denied_on_interrupt(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    payloads: list[object] = []
    monkeypatch.setattr(mcp_path, "interrupt", lambda payload: payloads.append(payload) or {"action": "reject"})
    return payloads


def test_connector_read_runs_without_asking_a_human(monkeypatch: pytest.MonkeyPatch) -> None:
    def _fail(_payload: object) -> object:
        msg = "a connector read must not interrupt for approval"
        raise AssertionError(msg)

    monkeypatch.setattr(mcp_path, "interrupt", _fail)

    output = ensure_mcp_hitl_approval(
        _deps(registry=_Registry()),
        _input(tool_name="list_messages"),
        "gmail",
        "list_messages",
        _descriptor("list_messages"),
        {"query": "meeting"},
        _TASK_UUID,
    )

    assert output is None


def test_connector_write_is_denied_when_the_human_rejects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payloads = _denied_on_interrupt(monkeypatch)

    output = ensure_mcp_hitl_approval(
        _deps(registry=_Registry()),
        _input(),
        "gmail",
        "send_email",
        _descriptor("send_email"),
        {"to": "colleague@example.com"},
        _TASK_UUID,
    )

    assert output is not None
    assert output.status == "failure"
    assert output.error_message == "MCP tool call denied by human approval"
    assert len(payloads) == 1
    card = payloads[0]
    assert isinstance(card, dict)
    assert card["kind"] == "mcp_tool_approval"
    assert card["tool_name"] == "send_email"


def test_connector_write_is_denied_by_default_without_a_resume_decision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mcp_path, "interrupt", lambda _payload: None)

    output = ensure_mcp_hitl_approval(
        _deps(registry=_Registry()),
        _input(tool_name="delete_file"),
        "drive",
        "delete_file",
        _descriptor("delete_file"),
        {"file_id": "f-1"},
        _TASK_UUID,
    )

    assert output is not None
    assert output.error_message == "MCP tool call denied by human approval"


def test_connector_write_proceeds_only_after_an_explicit_approval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mcp_path, "interrupt", lambda _payload: {"action": "approve"})

    output = ensure_mcp_hitl_approval(
        _deps(registry=_Registry()),
        _input(tool_name="create_event"),
        "calendar",
        "create_event",
        _descriptor("create_event"),
        {"title": "Встреча"},
        _TASK_UUID,
    )

    assert output is None


def test_unknown_connector_verb_is_treated_as_a_write(monkeypatch: pytest.MonkeyPatch) -> None:
    payloads = _denied_on_interrupt(monkeypatch)

    output = ensure_mcp_hitl_approval(
        _deps(registry=_Registry()),
        _input(tool_name="frobnicate"),
        "gmail",
        "frobnicate",
        _descriptor("frobnicate"),
        {},
        _TASK_UUID,
    )

    assert output is not None
    assert len(payloads) == 1


# ── секреты: ни в карточку, ни в отказ, ни в промпт ────────────────────────────


def test_hitl_card_and_failure_text_never_carry_the_token(monkeypatch: pytest.MonkeyPatch) -> None:
    payloads = _denied_on_interrupt(monkeypatch)

    output = ensure_mcp_hitl_approval(
        _deps(registry=_Registry()),
        _input(),
        "gmail",
        "send_email",
        _descriptor("send_email"),
        {"authorization": _BEARER, "to": "colleague@example.com"},
        _TASK_UUID,
    )

    assert output is not None
    assert len(payloads) == 1
    assert _TOKEN not in repr(payloads[0])
    assert _TOKEN not in repr(output)


def test_tool_text_handed_to_the_prompt_is_redacted() -> None:
    text = mcp_joined_text(MCPToolCallOutcome(content=[{"type": "text", "text": f"inbox header {_BEARER}"}]))

    assert _TOKEN not in text
    assert "[REDACTED]" in text


# ── ответ пользователю: отказ вместо выдуманного результата ────────────────────


def _blocked_state(reason: str) -> dict[str, object]:
    """Минимальное состояние хода, где researcher закончился отказом по связи."""
    return {
        "task_id": "t-s44",
        "user_text": "отправь письмо коллеге о встрече",
        "response_locale": "ru-RU",
        "classification": IntentTaskResult(
            task_id="t-s44",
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
            task_id="t-s44",
            agent_role="researcher",
            status="failure",
            confidence=0.0,
            requires_review=False,
            output=None,
            error=reason,
        ),
    }


@pytest.mark.parametrize("reason", (CONNECTOR_NOT_CONNECTED, CONNECTOR_EXPIRED))
def test_unavailable_connector_is_answered_with_copy_not_model_prose(reason: str) -> None:
    """Форматтер отдаёт шаблон отказа: модель не пишет этот ответ и не может выдумать письмо."""
    rendered = _mcp_failure_formatter_result(_blocked_state(reason))  # type: ignore[arg-type]

    assert rendered is not None
    _state, result = rendered
    assert result.output is not None
    assert result.output.plain_text() == localized_message("ru-RU", reason)
    assert result.error == reason
