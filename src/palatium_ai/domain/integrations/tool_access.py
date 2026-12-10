# src/palatium_ai/domain/integrations/tool_access.py

"""Какие инструменты коннектора вообще можно показать агенту этого пользователя (S4.4).

Три вопроса, на которые отвечает этот модуль, и ни на один из них нельзя ответить
«наверное»:

1. **Это инструмент коннектора?** — по карте ``MCP-сервер → плагин`` из каталога
   (``catalog.py``). Второй таблицы «какие серверы внешние» в продукте нет.
2. **Можно ли показать инструмент?** — только при ``action == "use"``, то есть когда
   администратор настроил клиент, пользователь подключил аккаунт и MCP-сервер
   опубликован. Остальные строки таблицы состояний дают машинную причину отказа, по
   которой агент обязан сказать «не подключено» / «переподключите», а не выдумать
   результат.
3. **Нужно ли подтверждение человека?** — read-глаголы (``search``/``list``/``get`` …)
   для коннекторов выполняются без HITL, всё остальное — с подтверждением. Это
   *fail-closed*: имя, которое каталог не узнал как чтение, попадает в ``unknown`` и
   требует подтверждения. Схемы инструментов коннекторов ещё не пинятся
   (``PlatformToolPin`` требует отпечаток inputSchema, а серверов нет), поэтому
   платформенный каталог — единственный владелец этого решения; серверные
   ``annotations``/self-attested readOnly не читаются вовсе.

Домен не делает I/O: ``connector_tool_access`` принимает уже собранные карточки
каталога, а хранилище связей читает application-сервис ``connector_tool_access``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, Literal

from palatium_ai.domain.integrations.catalog import PLUGIN_SPECS_SERVER_MAP, PluginEntry

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: Машинные коды отказа — те же, которыми OAuth-сервис отвечает API (S4.1):
#: закрытый словарь причин один на транспорт и на ответ агента.
CONNECTOR_NOT_CONNECTED: Final = "connector_not_connected"
CONNECTOR_EXPIRED: Final = "connector_expired"
CONNECTOR_NOT_CONFIGURED: Final = "connector_not_configured"
CONNECTOR_UNAVAILABLE: Final = "connector_unavailable"

CONNECTOR_BLOCK_REASONS: Final[tuple[str, ...]] = (
    CONNECTOR_NOT_CONNECTED,
    CONNECTOR_EXPIRED,
    CONNECTOR_NOT_CONFIGURED,
    CONNECTOR_UNAVAILABLE,
)

#: Класс инструмента коннектора. ``unknown`` — не «запись», а «каталог не поручится»;
#: такой инструмент всегда спрашивает человека, поэтому писать ``write`` было бы
#: догадкой о том, чего мы не проверяли.
ConnectorToolClass = Literal["read", "unknown"]

#: Закрытый список глаголов чтения. Совпадает с тем, что продукт называет чтением в
#: ADR-0043: поиск, список, карточка, скачивание. Всё остальное (``send``, ``create``,
#: ``update``, ``delete``, ``move``, ``upload``, ``reply`` …) — подтверждение.
_READ_VERBS: Final[frozenset[str]] = frozenset(
    {
        "search",
        "list",
        "get",
        "read",
        "fetch",
        "find",
        "download",
        "export",
        "count",
        "query",
        "whoami",
        "profile",
        "labels",
        "folders",
        "status",
        "me",
    }
)


def connector_server_names() -> frozenset[str]:
    """MCP-серверы, которые обслуживают коннекторы каталога."""
    return frozenset(PLUGIN_SPECS_SERVER_MAP)


def is_connector_server(server_name: str) -> bool:
    """``True`` — сервер принадлежит коннектору (не документному инструменту)."""
    return server_name in PLUGIN_SPECS_SERVER_MAP


def plugin_id_for_server(server_name: str) -> str | None:
    """Идентификатор плагина, которому принадлежит сервер (``None`` — не коннектор)."""
    return PLUGIN_SPECS_SERVER_MAP.get(server_name)


def _verb(tool_name: str) -> str:
    """Первый сегмент имени инструмента: ``list_messages`` → ``list``."""
    cleaned = tool_name.strip().lower()
    head, _, _rest = cleaned.partition("_")
    return head


def connector_tool_class(*, server_name: str, tool_name: str) -> ConnectorToolClass:
    """Класс инструмента коннектора по платформенному каталогу (fail-closed).

    Не коннекторный сервер здесь не классифицируется: вызывающий обязан сначала
    спросить ``is_connector_server``. Возврат ``read`` для чужого сервера ослабил бы
    HITL-гейт, поэтому такой вызов — ошибка программиста, а не «наверное, чтение».
    """
    if not is_connector_server(server_name):
        msg = f"{server_name!r} is not a connector server"
        raise ValueError(msg)
    return "read" if _verb(tool_name) in _READ_VERBS else "unknown"


def connector_tool_requires_confirmation(*, server_name: str, tool_name: str) -> bool:
    """Нужно ли подтверждение человека до вызова инструмента коннектора."""
    return connector_tool_class(server_name=server_name, tool_name=tool_name) != "read"


@dataclass(frozen=True, slots=True)
class ConnectorToolAccess:
    """Итог гейта для одного пользователя: что можно, а что и почему нельзя."""

    #: Серверы коннекторов, инструменты которых агент вправе видеть и вызывать.
    allowed_servers: frozenset[str] = field(default_factory=frozenset)
    #: ``server_name → машинный код отказа`` для остальных коннекторов.
    blocked: Mapping[str, str] = field(default_factory=dict)

    def allows(self, server_name: str) -> bool:
        """Можно ли показывать инструменты этого сервера."""
        if not is_connector_server(server_name):
            return True
        return server_name in self.allowed_servers

    def blocked_reason(self, server_name: str) -> str | None:
        """Машинный код отказа для сервера коннектора; ``None`` — не заблокирован."""
        if not is_connector_server(server_name):
            return None
        return self.blocked.get(server_name)

    def filter_servers(self, server_names: Iterable[str]) -> tuple[str, ...]:
        """Оставить серверы, чьи инструменты разрешены (порядок сохраняется)."""
        return tuple(name for name in server_names if self.allows(name))


def connector_tool_access(entries: Iterable[PluginEntry]) -> ConnectorToolAccess:
    """Гейт из карточек каталога: только ``use`` открывает инструменты (fail-closed).

    ``use`` — единственная строка таблицы состояний, где выполнены все три факта
    (клиент администратора, связь пользователя, опубликованный сервер). Любая другая
    строка — отказ с причиной, которую агент обязан назвать пользователю.
    """
    allowed: set[str] = set()
    blocked: dict[str, str] = {}
    for entry in entries:
        if entry.kind != "connector":
            continue
        server = _server_for_plugin(entry.id)
        if server is None:
            continue
        if entry.action == "use":
            allowed.add(server)
        else:
            blocked[server] = _block_reason(entry)
    return ConnectorToolAccess(allowed_servers=frozenset(allowed), blocked=blocked)


def _server_for_plugin(plugin_id: str) -> str | None:
    for server, pid in PLUGIN_SPECS_SERVER_MAP.items():
        if pid == plugin_id:
            return server
    return None


def _block_reason(entry: PluginEntry) -> str:
    """Строка таблицы состояний → машинный код отказа (без пользовательского текста)."""
    if entry.action == "reconnect":
        return CONNECTOR_EXPIRED
    if entry.action in {"sign_in", "connect_account"}:
        return CONNECTOR_NOT_CONNECTED
    # ``unavailable``: либо администратор не настроил клиент, либо сервер не опубликован.
    if entry.reason == "not_configured":
        return CONNECTOR_NOT_CONFIGURED
    return CONNECTOR_UNAVAILABLE


__all__ = [
    "CONNECTOR_BLOCK_REASONS",
    "CONNECTOR_EXPIRED",
    "CONNECTOR_NOT_CONFIGURED",
    "CONNECTOR_NOT_CONNECTED",
    "CONNECTOR_UNAVAILABLE",
    "ConnectorToolAccess",
    "ConnectorToolClass",
    "connector_server_names",
    "connector_tool_access",
    "connector_tool_class",
    "connector_tool_requires_confirmation",
    "is_connector_server",
    "plugin_id_for_server",
]
