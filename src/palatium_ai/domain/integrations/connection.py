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

    ``account_label`` — «какой аккаунт подключён» (адрес почты из OIDC userinfo). Это
    не секрет и не токен: строка нужна человеку, чтобы отличить личный ящик от рабочего.
    Не пришла — ``None``, и карточка не выдумывает адрес.
    """

    plugin_id: str
    status: PluginConnectionState
    connected_at: datetime | None = None
    expires_at: datetime | None = None
    scopes: tuple[str, ...] = field(default_factory=tuple)
    secret_ref: str | None = None
    account_label: str | None = None
    #: Машинный код последнего отказа (``refresh_rejected`` и т.п.). Текст провайдера
    #: сюда не попадает: строка читается витриной.
    last_error: str | None = None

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


def secret_ref_for(plugin_id: str) -> str:
    """Детерминированный адрес токенов в секрет-сторе.

    Не случайный: повторный вход перезаписывает ровно тот же адрес, а ``disconnect``
    не должен искать «какой из рефов прошлый». Пара ``(user_id, secret_ref)`` — ключ
    хранилища, поэтому один пользователь не перетрёт секрет другого.
    """
    pid = plugin_id.strip()
    if not pid:
        msg = "secret_ref requires a non-empty plugin_id"
        raise ValueError(msg)
    return f"connector:{pid}"


class PluginConnectionStorePort(Protocol):
    """Связи пользователя: чтение для витрины и запись для OAuth-обмена (S4.1)."""

    async def list_connections(self, *, user_id: str) -> tuple[PluginConnection, ...]:
        """Все связи пользователя (включая ``expired``): карточка различает их."""
        ...

    async def upsert_connection(
        self,
        *,
        user_id: str,
        org_id: str,
        connection: PluginConnection,
    ) -> None:
        """Записать связь ``connected`` после успешного входа (одна строка на пару)."""
        ...

    async def mark_expired(self, *, user_id: str, plugin_id: str, reason: str) -> bool:
        """Связь перестала работать: ``expired`` + машинный код, без потери строки."""
        ...

    async def delete_connection(self, *, user_id: str, plugin_id: str) -> bool:
        """Удалить связь; ``False`` — её не было (повторный ``disconnect`` идемпотентен)."""
        ...


class ConnectorSecretStorePort(Protocol):
    """Зашифрованные токены пользователя. Значение — уже шифротекст (``ConnectorSecretBox``)."""

    async def put_secret(self, *, user_id: str, secret_ref: str, sealed: str) -> None:
        """Сохранить/перезаписать шифротекст по адресу ``(user_id, secret_ref)``."""
        ...

    async def get_secret(self, *, user_id: str, secret_ref: str) -> str | None:
        """Прочитать шифротекст; ``None`` — секрета нет (связь без токенов)."""
        ...

    async def delete_secret(self, *, user_id: str, secret_ref: str) -> bool:
        """Удалить секрет; ``False`` — его не было."""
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
    "ConnectorSecretStorePort",
    "PluginConnection",
    "PluginConnectionState",
    "PluginConnectionStorePort",
    "effective_states",
    "secret_ref_for",
]
