# src/palatium_ai/application/services/connector_tool_access.py

"""Гейт инструментов коннекторов по ``user_id`` сессии (ADR-0043 S4.4).

Читает **связи вызывающего** и собирает тот же каталог, что видит витрина
(``plugin_catalog``): второй таблицы состояний нет, поэтому «можно нажать» и «можно
вызвать» не могут разойтись. Правило вывода — доменное
(``domain/integrations/tool_access.py``), здесь только I/O и отказ по умолчанию.

Отказ по умолчанию (fail-closed):

* нет хранилища связей — все коннекторы закрыты;
* пустой ``user_id`` — запрос к БД не выполняется, всё закрыто;
* хранилище упало — коннекторы закрыты как ``connector_unavailable``, ход продолжается
  (документные инструменты и корпоративный поиск от этого не зависят).

Токенов здесь нет и быть не может: ``PluginConnection`` хранит только ``secret_ref``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import structlog

from sqlalchemy.exc import SQLAlchemyError

from palatium_ai.domain.integrations.catalog import plugin_catalog
from palatium_ai.domain.integrations.tool_access import (
    CONNECTOR_NOT_CONNECTED,
    CONNECTOR_UNAVAILABLE,
    ConnectorToolAccess,
    connector_server_names,
    connector_tool_access,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from palatium_ai.domain.integrations.connection import (
        PluginConnection,
        PluginConnectionStorePort,
    )
    from palatium_ai.domain.ports.connector_access import ConnectorToolAccessPort

logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ConnectorToolAccessService:
    """Application-сервис: связи пользователя → права на инструменты коннекторов."""

    connections: PluginConnectionStorePort | None = None
    #: Опубликованные MCP-серверы (``MCPRegistry.list_servers``) — вызывается на каждый
    #: resolve, чтобы появившийся сервер не требовал перезапуска графа.
    connector_servers: Callable[[], frozenset[str]] = connector_server_names
    #: Провайдеры, для которых администратор задал OAuth-клиент.
    oauth_providers: Callable[[], frozenset[str]] = field(default=lambda: frozenset[str]())
    #: Часы для срока жизни связи; один resolve — одно мгновение.
    now: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))

    async def resolve(self, *, user_id: str) -> ConnectorToolAccess:
        """Права пользователя; без личности и без хранилища — всё закрыто."""
        uid = (user_id or "").strip()
        if not uid:
            # Анонимный/непривязанный ход не должен видеть ни одного внешнего инструмента.
            return _all_blocked(self.connector_servers(), CONNECTOR_NOT_CONNECTED)
        store = self.connections
        if store is None:
            return _all_blocked(self.connector_servers(), CONNECTOR_NOT_CONNECTED)
        try:
            records = await store.list_connections(user_id=uid)
        except SQLAlchemyError:
            # Витрина недоступна — инструменты тоже: без строки связи нельзя доказать
            # ни один ``connected``. Ход не падает, но внешних инструментов в нём нет.
            logger.warning("connectors.access.store_unavailable")
            return _all_blocked(self.connector_servers(), CONNECTOR_UNAVAILABLE)
        entries = plugin_catalog(
            connector_servers=self.connector_servers(),
            oauth_providers=self.oauth_providers(),
            connections=_by_plugin(records),
            now=self.now(),
        )
        return connector_tool_access(entries)


def _by_plugin(records: tuple[PluginConnection, ...]) -> dict[str, PluginConnection]:
    return {record.plugin_id: record for record in records}


def _all_blocked(servers: frozenset[str], reason: str) -> ConnectorToolAccess:
    return ConnectorToolAccess(
        allowed_servers=frozenset(),
        blocked={server: reason for server in sorted(servers)},
    )


async def resolve_connector_tool_access(
    access: ConnectorToolAccessPort | None,
    *,
    user_id: str | None,
) -> ConnectorToolAccess:
    """Гейт из порта; не поданный порт — ни одного внешнего инструмента (fail-closed)."""
    if access is None:
        return _all_blocked(connector_server_names(), CONNECTOR_NOT_CONNECTED)
    return await access.resolve(user_id=(user_id or "").strip())


async def allowed_connector_servers(
    access: ConnectorToolAccessPort | None,
    *,
    user_id: str | None,
) -> frozenset[str]:
    """Только разрешённые серверы коннекторов — аргумент фильтра индекса возможностей."""
    resolved = await resolve_connector_tool_access(access, user_id=user_id)
    return resolved.allowed_servers


__all__ = [
    "ConnectorToolAccessService",
    "allowed_connector_servers",
    "resolve_connector_tool_access",
]
