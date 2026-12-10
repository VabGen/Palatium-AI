# src/palatium_ai/infrastructure/security/oauth_state_store.py

"""Короткоживущий ``state`` OAuth-входа в Redis (ADR-0043 S4.1).

``state`` — единственная нить между «кто начал вход» и «кто вернулся от провайдера»:
callback приходит без Bearer-токена, и без state мы не знаем пользователя. Поэтому:

* одноразовость — ``GETDEL``: повторное предъявление state не находит записи;
* срок жизни — TTL из ``CONNECTORS_OAUTH_STATE_TTL_SECONDS``; брошенный вход не висит вечно;
* адрес — SHA-256 от state, а не сам state: ключи Redis видны в ``MONITOR``/дампах, и
  значение, по которому можно завершить чужой вход, там лежать не должно.

Отдельный порт (протокол) позволяет сервису тестироваться без Redis. Реальная
реализация пишет JSON: ``user_id``, ``org_id``, ``plugin_id``, ``provider``,
``verifier``, ``redirect_uri``.
"""

from __future__ import annotations

import hashlib
import json

from typing import TYPE_CHECKING, Final, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping

    from redis.asyncio import Redis

_KEY_PREFIX: Final[str] = "connectors:oauth_state:"
_REQUIRED_FIELDS: Final[tuple[str, ...]] = (
    "user_id",
    "org_id",
    "plugin_id",
    "provider",
    "verifier",
    "redirect_uri",
)


class OAuthStateStoreError(RuntimeError):
    """Запись/чтение state невозможно: вход нельзя ни начать, ни завершить."""


def state_fingerprint(state: str) -> str:
    """SHA-256 (hex) от state — адрес в Redis и значение cookie-привязки."""
    cleaned = state.strip()
    if not cleaned:
        msg = "OAuth state must not be empty"
        raise ValueError(msg)
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


class OAuthStateStorePort(Protocol):
    """Хранилище начатых OAuth-входов."""

    async def put(self, *, state: str, payload: Mapping[str, str]) -> None:
        """Сохранить вход на TTL; повторная запись того же state не нужна."""
        ...

    async def take(self, *, state: str) -> dict[str, str] | None:
        """Забрать и удалить вход (одноразово); ``None`` — истёк или уже использован."""
        ...


def _validate_payload(payload: Mapping[str, str]) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for field in _REQUIRED_FIELDS:
        value = payload.get(field)
        if not isinstance(value, str) or not value.strip():
            msg = f"OAuth state payload is missing {field}"
            raise ValueError(msg)
        cleaned[field] = value.strip()
    return cleaned


class RedisOAuthStateStore:
    """``connectors:oauth_state:<sha256>`` → JSON на TTL, чтение с удалением."""

    def __init__(self, redis_client: Redis, *, ttl_seconds: int) -> None:
        ttl = int(ttl_seconds)
        if ttl <= 0:
            msg = "OAuth state ttl must be positive"
            raise ValueError(msg)
        self._redis = redis_client
        self._ttl = ttl

    @staticmethod
    def key_for(*, state: str) -> str:
        return f"{_KEY_PREFIX}{state_fingerprint(state)}"

    async def put(self, *, state: str, payload: Mapping[str, str]) -> None:
        data = _validate_payload(payload)
        await self._redis.set(
            self.key_for(state=state),
            json.dumps(data, sort_keys=True, separators=(",", ":")),
            ex=self._ttl,
        )

    async def take(self, *, state: str) -> dict[str, str] | None:
        raw = await self._redis.getdel(self.key_for(state=state))
        if raw is None:
            return None
        text = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
        try:
            parsed = json.loads(text)
        except ValueError as exc:
            raise OAuthStateStoreError("stored OAuth state is not valid JSON") from exc
        if not isinstance(parsed, dict):
            raise OAuthStateStoreError("stored OAuth state is not an object")
        return _validate_payload({str(key): value for key, value in parsed.items()})


__all__ = [
    "OAuthStateStoreError",
    "OAuthStateStorePort",
    "RedisOAuthStateStore",
    "state_fingerprint",
]
