# src/palatium_ai/domain/integrations/connection.py

"""Состояние подключения коннектора к аккаунту пользователя (ADR-0043 S4.0).

Три состояния, и каждое — факт, а не намерение:

* ``not_connected`` — пользователь ещё не дал доступ (нет связи в хранилище);
* ``connected`` — связь есть и не истекла;
* ``expired`` — связь была, но провайдер её больше не примет (истёк refresh token,
  отозван доступ, сменился пароль приложения).

Почему ``expired`` отдельное состояние, а не «просто not_connected»: человек уже
проходил вход, и предложение «Войти» вместо «Переподключить» скрывает, что доступ
сломался. Четвёртая строка таблицы кнопок появляется сразу, как только истекает refresh
token, — иначе UI молча теряет аккаунт.

Срок жизни связи — ``expires_at``. Он означает **смерть связи**, а не срок access token:
Google в режиме Testing выдаёт refresh token на 7 дней, тогда как access token живёт час
и обновляется незаметно. Сравнивать здесь access-токен с часами значило бы показывать
«Переподключить» каждый час при работающей связи.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Final, Literal, Protocol

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: Закрытый словарь состояний связи. Совпадает с CHECK-констрейнтом таблицы.
PluginConnectionState = Literal["not_connected", "connected", "expired"]

PLUGIN_CONNECTION_STATES: Final[tuple[PluginConnectionState, ...]] = (
    "not_connected",
    "connected",
    "expired",
)


@dataclass(frozen=True, slots=True)
class PluginConnection:
    """Связь пользователь ↔ коннектор. Токенов здесь нет — только ссылка на секрет.

    ``secret_ref`` указывает, где в секрет-сторе лежат токены (S4.1 пишет их туда же
    по этой ссылке). Хранить сами токены в строке связи нельзя: тогда любая выборка
    связи (а их читает и UI, и телеметрия) становится выборкой секрета.
    """

    plugin_id: str
    status: PluginConnectionState
    connected_at: datetime | None = None
    expires_at: datetime | None = None
    scopes: tuple[str, ...] = field(default_factory=tuple)
    secret_ref: str | None = None

    def effective_state(self, *, now: datetime) -> PluginConnectionState:
        """Состояние с учётом срока жизни связи.

        ``expired`` из БД остаётся ``expired``; ``connected`` с прошедшим ``expires_at``
        тоже ``expired`` — иначе строка «связь жива» переживёт сам доступ и карточка
        предложит «Использовать» инструмент, который уже не авторизуется.
        """
        if self.status == "not_connected":
            return "not_connected"
        if self.status == "expired":
            return "expired"
        if self.expires_at is not None and self.expires_at <= now:
            return "expired"
        return "connected"


class PluginConnectionStorePort(Protocol):
    """Чтение связей пользователя. Записи в S4.0 нет — см. ``Postgres…Repository``."""

    async def list_connections(self, *, user_id: str) -> tuple[PluginConnection, ...]:
        """Все связи пользователя (включая ``expired``): карточка различает их."""
        ...


def effective_states(
    connections: Iterable[PluginConnection],
    *,
    now: datetime,
) -> Mapping[str, PluginConnectionState]:
    """``plugin_id → состояние`` для каталога, с учётом срока жизни связи."""
    return {connection.plugin_id: connection.effective_state(now=now) for connection in connections}


__all__ = [
    "PLUGIN_CONNECTION_STATES",
    "PluginConnection",
    "PluginConnectionState",
    "PluginConnectionStorePort",
    "effective_states",
]
