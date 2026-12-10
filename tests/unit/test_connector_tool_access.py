# tests/unit/test_connector_tool_access.py

"""S4.4: набор инструментов коннектора принадлежит пользователю сессии (ADR-0043).

Гейт отвечает на три вопроса, и все три проверяются здесь фактом:

* **что видит модель** — ``MCPCapabilityIndex.discover(allowed_servers=...)`` прячет
  инструменты коннектора у пользователя без связи, поэтому «не подключено, но всё же
  вызвано» недостижимо уже на этапе выбора инструмента;
* **что решает домен** — ``connector_tool_access`` переводит строку каталога в машинный
  код отказа (``not_connected`` / ``expired`` / ``not_configured`` / ``unavailable``),
  а не в догадку «наверное, не подключено»;
* **что подтверждает человек** — read-глагол коннектора не спрашивает подтверждения,
  всё остальное (``send`` / ``create`` / ``delete`` и любое незнакомое имя) спрашивает;
  это fail-closed по умолчанию.

Изоляция пользователей проверяется на уровне хранилища: у ``alice`` строка связи есть,
``bob`` получает пустой набор, и запросы к хранилищу не смешиваются.
"""

from __future__ import annotations

import logging

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from sqlalchemy.exc import SQLAlchemyError

from palatium_ai.application.agents.formatter.messages import localized_message
from palatium_ai.application.services.connector_tool_access import (
    ConnectorToolAccessService,
    allowed_connector_servers,
    resolve_connector_tool_access,
)
from palatium_ai.application.services.mcp_capabilities import MCPCapabilityIndex
from palatium_ai.domain.integrations import PluginConnection, plugin_catalog
from palatium_ai.domain.integrations.tool_access import (
    CONNECTOR_EXPIRED,
    CONNECTOR_NOT_CONFIGURED,
    CONNECTOR_NOT_CONNECTED,
    CONNECTOR_UNAVAILABLE,
    ConnectorToolAccess,
    connector_server_names,
    connector_tool_access,
    connector_tool_class,
    connector_tool_requires_confirmation,
    is_connector_server,
)
from palatium_ai.domain.mcp.models import MCPToolSummary

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

_NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
_SERVERS = frozenset({"gmail", "calendar", "drive", "outlook", "email"})
_PROVIDERS = frozenset({"google", "microsoft"})


class _Store:
    """Пользовательское хранилище связей: у каждого ``user_id`` своя строка (RLS в миниатюре)."""

    def __init__(
        self,
        by_user: Mapping[str, Sequence[PluginConnection]] | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self._by_user = dict(by_user or {})
        self._error = error
        self.asked_for: list[str] = []

    async def list_connections(self, *, user_id: str) -> tuple[PluginConnection, ...]:
        self.asked_for.append(user_id)
        if self._error is not None:
            raise self._error
        return tuple(self._by_user.get(user_id, ()))


class _Registry:
    """Минимальный реестр MCP: только то, что нужно ``discover``."""

    def __init__(self, tools: Mapping[str, Sequence[str]]) -> None:
        self._tools = {server: tuple(names) for server, names in tools.items()}

    def list_servers(self) -> list[str]:
        return list(self._tools)

    async def list_tool_summaries(self, server_name: str) -> list[MCPToolSummary]:
        return [MCPToolSummary(name=name, description="read and send mail") for name in self._tools[server_name]]


def _connection(
    plugin_id: str,
    status: str,
    *,
    expires_at: datetime | None = None,
) -> PluginConnection:
    return PluginConnection(
        plugin_id=plugin_id,
        status=status,  # type: ignore[arg-type]  # тест перечисляет литералы по имени
        connected_at=_NOW,
        expires_at=expires_at,
        scopes=("scope.read",),
        secret_ref=None if status == "not_connected" else f"connector:{plugin_id}",
    )


def _service(
    store: _Store | None,
    *,
    servers: frozenset[str] = _SERVERS,
    providers: frozenset[str] = _PROVIDERS,
    now: datetime = _NOW,
) -> ConnectorToolAccessService:
    return ConnectorToolAccessService(
        connections=store,
        connector_servers=lambda: servers,
        oauth_providers=lambda: providers,
        now=lambda: now,
    )


def _catalog_access(
    *,
    connections: Mapping[str, PluginConnection] | None = None,
    servers: frozenset[str] = _SERVERS,
    providers: frozenset[str] = _PROVIDERS,
    now: datetime = _NOW,
) -> ConnectorToolAccess:
    entries = plugin_catalog(
        connector_servers=servers,
        oauth_providers=providers,
        connections=connections,
        now=now,
    )
    return connector_tool_access(entries)


# ── домен: строка каталога → машинный код отказа ────────────────────────────────


def test_domain_translates_catalog_rows_into_machine_reasons() -> None:
    access = _catalog_access(
        connections={
            "gmail": _connection("gmail", "connected"),
            "outlook": _connection("outlook", "expired"),
        }
    )

    assert access.allowed_servers == frozenset({"gmail"})
    assert access.allows("gmail")
    assert access.blocked_reason("outlook") == CONNECTOR_EXPIRED
    assert access.blocked_reason("calendar") == CONNECTOR_NOT_CONNECTED


def test_expired_state_is_expired_even_when_the_row_still_says_connected() -> None:
    """Срок жизни связи — часть состояния: просроченный доступ это не «подключено»."""
    access = _catalog_access(connections={"gmail": _connection("gmail", "connected", expires_at=_NOW - timedelta(seconds=1))})

    assert access.allowed_servers == frozenset()
    assert access.blocked_reason("gmail") == CONNECTOR_EXPIRED


def test_connected_account_without_a_published_server_blocks_the_call() -> None:
    """Аккаунт подключён, но вызывать нечего — «недоступно», а не «использовать»."""
    access = _catalog_access(
        connections={"drive": _connection("drive", "connected")},
        servers=frozenset({"gmail"}),
    )

    assert access.allowed_servers == frozenset()
    assert access.blocked_reason("drive") == CONNECTOR_UNAVAILABLE


def test_removed_admin_client_blocks_as_not_configured() -> None:
    access = _catalog_access(
        connections={"gmail": _connection("gmail", "connected")},
        providers=frozenset(),
    )

    assert access.allowed_servers == frozenset()
    assert access.blocked_reason("gmail") == CONNECTOR_NOT_CONFIGURED


def test_filter_servers_keeps_order_and_drops_only_blocked_connectors() -> None:
    access = _catalog_access(connections={"gmail": _connection("gmail", "connected")})

    assert access.filter_servers(["edms", "gmail", "calendar", "platform"]) == ("edms", "gmail", "platform")


def test_document_servers_are_never_connector_blocked() -> None:
    access = _catalog_access()

    for server in ("edms", "analytics", "platform"):
        assert access.allows(server)
        assert access.blocked_reason(server) is None
        assert not is_connector_server(server)


# ── сервис: связи пользователя → права ─────────────────────────────────────────


@pytest.mark.asyncio()
async def test_connected_user_sees_only_the_connector_they_linked() -> None:
    service = _service(_Store({"alice": [_connection("gmail", "connected")]}))

    access = await service.resolve(user_id="alice")

    assert access.allowed_servers == frozenset({"gmail"})
    for server in ("calendar", "drive", "outlook", "email"):
        assert access.blocked_reason(server) == CONNECTOR_NOT_CONNECTED


@pytest.mark.asyncio()
async def test_second_user_without_a_link_has_no_connector_tools() -> None:
    store = _Store({"alice": [_connection("gmail", "connected")]})
    service = _service(store)

    alice = await service.resolve(user_id="alice")
    bob = await service.resolve(user_id="bob")

    assert alice.allowed_servers == frozenset({"gmail"})
    assert bob.allowed_servers == frozenset()
    assert bob.blocked_reason("gmail") == CONNECTOR_NOT_CONNECTED
    # Хранилище спрашивали ровно про того пользователя, чей ход исполняется.
    assert store.asked_for == ["alice", "bob"]


@pytest.mark.asyncio()
async def test_expired_connection_tells_the_user_to_reconnect() -> None:
    service = _service(_Store({"alice": [_connection("gmail", "expired")]}))

    access = await service.resolve(user_id="alice")

    assert access.allowed_servers == frozenset()
    assert access.blocked_reason("gmail") == CONNECTOR_EXPIRED


@pytest.mark.asyncio()
async def test_expired_by_clock_is_not_treated_as_connected() -> None:
    service = _service(_Store({"alice": [_connection("gmail", "connected", expires_at=_NOW - timedelta(minutes=1))]}))

    access = await service.resolve(user_id="alice")

    assert access.blocked_reason("gmail") == CONNECTOR_EXPIRED


@pytest.mark.asyncio()
async def test_empty_session_user_never_reaches_the_store() -> None:
    store = _Store({"alice": [_connection("gmail", "connected")]})
    access = await _service(store).resolve(user_id="   ")

    assert access.allowed_servers == frozenset()
    assert access.blocked == dict.fromkeys(sorted(connector_server_names()), CONNECTOR_NOT_CONNECTED)
    assert store.asked_for == []


@pytest.mark.asyncio()
async def test_missing_store_keeps_every_connector_closed() -> None:
    access = await _service(None).resolve(user_id="alice")

    assert access.allowed_servers == frozenset()
    assert access.blocked_reason("gmail") == CONNECTOR_NOT_CONNECTED


@pytest.mark.asyncio()
async def test_store_outage_closes_connectors_without_leaking_its_message(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Падение хранилища — ``connector_unavailable``, но текст провайдера не утекает."""
    marker = "Bearer abcdefghijklmnopqrstuvwx"
    service = _service(_Store(error=SQLAlchemyError(f"connect failed: {marker}")))

    with caplog.at_level(logging.DEBUG):
        access = await service.resolve(user_id="alice")

    assert access.allowed_servers == frozenset()
    assert access.blocked_reason("gmail") == CONNECTOR_UNAVAILABLE
    assert marker not in repr(access)
    assert "abcdefghijklmnopqrstuvwx" not in caplog.text


@pytest.mark.asyncio()
async def test_missing_port_is_closed_by_default() -> None:
    access = await resolve_connector_tool_access(None, user_id="alice")

    assert access.allowed_servers == frozenset()
    assert access.blocked_reason("gmail") == CONNECTOR_NOT_CONNECTED


@pytest.mark.asyncio()
async def test_allowed_connector_servers_returns_only_the_session_users_set() -> None:
    service = _service(_Store({"alice": [_connection("gmail", "connected")]}))

    assert await allowed_connector_servers(service, user_id="alice") == frozenset({"gmail"})
    assert await allowed_connector_servers(service, user_id="bob") == frozenset()
    assert await allowed_connector_servers(None, user_id="alice") == frozenset()


# ── индекс возможностей: фильтр по пользователю ─────────────────────────────────


@pytest.mark.asyncio()
async def test_unlinked_user_has_no_connector_tools_in_the_capability_index() -> None:
    index = MCPCapabilityIndex(_Registry({"gmail": ("send_email",), "edms": ("search_documents",)}))

    hidden = await index.discover(allowed_servers=frozenset())
    allowed = await index.discover(allowed_servers=frozenset({"gmail"}))

    assert {binding.server_name for binding in hidden} == {"edms"}
    assert {binding.server_name for binding in allowed} == {"gmail", "edms"}


@pytest.mark.asyncio()
async def test_cached_inventory_does_not_leak_one_users_tools_to_another() -> None:
    """Кэш — инвентарь развёртывания; права применяются на выдаче, а не на заполнении."""
    index = MCPCapabilityIndex(_Registry({"gmail": ("send_email",), "edms": ("search_documents",)}))

    warm = await index.discover()
    hidden = await index.discover(allowed_servers=frozenset())

    assert {binding.server_name for binding in warm} == {"gmail", "edms"}
    assert {binding.server_name for binding in hidden} == {"edms"}


# ── HITL: что выполняется без человека, а что нет ───────────────────────────────


@pytest.mark.parametrize(
    "tool_name",
    (
        "search_messages",
        "list_events",
        "get_file",
        "read_email",
        "fetch_profile",
        "find_documents",
        "download_file",
        "export_contacts",
        "count_messages",
        "query_drive",
        "whoami",
        "status",
    ),
)
def test_connector_read_verbs_do_not_require_confirmation(tool_name: str) -> None:
    assert connector_tool_class(server_name="gmail", tool_name=tool_name) == "read"
    assert connector_tool_requires_confirmation(server_name="gmail", tool_name=tool_name) is False


@pytest.mark.parametrize(
    "tool_name",
    (
        "send_email",
        "create_event",
        "update_event",
        "delete_file",
        "move_message",
        "upload_file",
        "reply_email",
        "frobnicate",
    ),
)
def test_connector_write_and_unknown_verbs_require_confirmation(tool_name: str) -> None:
    assert connector_tool_requires_confirmation(server_name="calendar", tool_name=tool_name) is True


def test_non_connector_server_is_a_programming_error() -> None:
    with pytest.raises(ValueError, match="not a connector server"):
        connector_tool_class(server_name="edms", tool_name="search_documents")


# ── что видит человек: отказ называет действие ─────────────────────────────────


@pytest.mark.parametrize(
    "reason",
    (CONNECTOR_NOT_CONNECTED, CONNECTOR_EXPIRED, CONNECTOR_NOT_CONFIGURED, CONNECTOR_UNAVAILABLE),
)
def test_every_block_reason_has_copy_in_both_locales(reason: str) -> None:
    assert localized_message("ru", reason)
    assert localized_message("en", reason)


def test_unconnected_copy_sends_the_user_to_the_plugins_section() -> None:
    ru = localized_message("ru", CONNECTOR_NOT_CONNECTED)
    en = localized_message("en", CONNECTOR_NOT_CONNECTED)

    assert "Плагины" in ru
    assert "Plugins" in en


def test_expired_copy_asks_for_a_reconnect() -> None:
    assert "переподключить" in localized_message("ru", CONNECTOR_EXPIRED).lower()
    assert "reconnect" in localized_message("en", CONNECTOR_EXPIRED).lower()
