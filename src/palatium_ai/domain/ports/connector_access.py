# src/palatium_ai/domain/ports/connector_access.py

"""Порт гейта инструментов коннекторов: что агенту этого пользователя разрешено (S4.4).

Гейт — application-сервис (он читает связи пользователя из хранилища), но правило, по
которому принимается решение, живёт в домене (``domain/integrations/tool_access.py``).
Агенты получают этот порт и не знают, откуда взялся ответ.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from palatium_ai.domain.integrations.tool_access import ConnectorToolAccess


class ConnectorToolAccessPort(Protocol):
    """Права пользователя на инструменты коннекторов в одном вызове."""

    async def resolve(self, *, user_id: str) -> ConnectorToolAccess:
        """Собрать гейт для вызывающего пользователя (пустой ``user_id`` — всё закрыто)."""
        ...


__all__ = ["ConnectorToolAccessPort"]
