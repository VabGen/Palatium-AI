# tests/unit/test_oauth_state_store.py

"""Redis-хранилище начатых OAuth-входов (ADR-0043 S4.1).

``state`` — единственная нить между «кто начал вход» и «кто вернулся от провайдера»:
callback приходит без Bearer. Поэтому ключ — SHA-256 от state (в дампе Redis не должно
лежать значение, которым можно завершить чужой вход), а чтение удаляет запись: повторный
callback не находит ничего.
"""

from __future__ import annotations

import json

import pytest

from palatium_ai.infrastructure.security.oauth_state_store import (
    OAuthStateStoreError,
    RedisOAuthStateStore,
    state_fingerprint,
)

_PAYLOAD = {
    "user_id": "user-1",
    "org_id": "org-1",
    "plugin_id": "gmail",
    "provider": "google",
    "verifier": "v" * 64,
    "redirect_uri": "https://app.example/api/connectors/google/callback",
}


class _Redis:
    """Минимальный двойник ``redis.asyncio.Redis``: set с TTL и getdel."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    async def set(self, key: str, value: str, *, ex: int) -> None:
        self.data[key] = value
        self.ttls[key] = ex

    async def getdel(self, key: str) -> bytes | None:
        value = self.data.pop(key, None)
        return None if value is None else value.encode("utf-8")


def _store(ttl: int = 600) -> tuple[RedisOAuthStateStore, _Redis]:
    redis = _Redis()
    return RedisOAuthStateStore(redis, ttl_seconds=ttl), redis  # type: ignore[arg-type]


def test_fingerprint_is_sha256_and_hides_the_state() -> None:
    fingerprint = state_fingerprint("secret-state")

    assert len(fingerprint) == 64
    assert fingerprint == state_fingerprint("secret-state")
    assert fingerprint != state_fingerprint("secret-statf")
    assert "secret-state" not in fingerprint


def test_fingerprint_refuses_an_empty_state() -> None:
    with pytest.raises(ValueError):
        state_fingerprint("   ")


def test_key_is_prefixed_and_derived_from_the_fingerprint() -> None:
    key = RedisOAuthStateStore.key_for(state="secret-state")

    assert key == f"connectors:oauth_state:{state_fingerprint('secret-state')}"
    assert "secret-state" not in key


@pytest.mark.asyncio()
async def test_put_writes_json_with_the_configured_ttl() -> None:
    store, redis = _store(ttl=120)

    await store.put(state="s", payload=_PAYLOAD)

    key = RedisOAuthStateStore.key_for(state="s")
    assert redis.ttls[key] == 120
    assert json.loads(redis.data[key]) == _PAYLOAD


@pytest.mark.asyncio()
async def test_take_returns_the_payload_once() -> None:
    store, _redis = _store()
    await store.put(state="s", payload=_PAYLOAD)

    first = await store.take(state="s")
    second = await store.take(state="s")

    assert first == _PAYLOAD
    assert second is None, "повторный callback не должен завершать вход второй раз"


@pytest.mark.asyncio()
async def test_take_of_an_unknown_state_is_none() -> None:
    store, _redis = _store()

    assert await store.take(state="never-put") is None


@pytest.mark.asyncio()
async def test_put_strips_values_and_rejects_missing_fields() -> None:
    store, _redis = _store()

    await store.put(state="s", payload={**_PAYLOAD, "user_id": "  user-1  "})
    assert (await store.take(state="s"))["user_id"] == "user-1"

    with pytest.raises(ValueError, match="org_id"):
        await store.put(state="s2", payload={key: value for key, value in _PAYLOAD.items() if key != "org_id"})


@pytest.mark.asyncio()
async def test_put_rejects_a_blank_required_field() -> None:
    store, _redis = _store()

    with pytest.raises(ValueError, match="verifier"):
        await store.put(state="s", payload={**_PAYLOAD, "verifier": "  "})


@pytest.mark.asyncio()
async def test_corrupted_stored_json_is_a_store_error() -> None:
    store, redis = _store()
    key = RedisOAuthStateStore.key_for(state="s")
    redis.data[key] = "{not json"

    with pytest.raises(OAuthStateStoreError, match="JSON"):
        await store.take(state="s")


@pytest.mark.asyncio()
async def test_a_stored_non_object_is_a_store_error() -> None:
    store, redis = _store()
    key = RedisOAuthStateStore.key_for(state="s")
    redis.data[key] = '["not", "an", "object"]'

    with pytest.raises(OAuthStateStoreError, match="object"):
        await store.take(state="s")


@pytest.mark.asyncio()
async def test_a_stored_object_missing_fields_is_rejected() -> None:
    """Запись, у которой нет ``verifier``, не должна превратиться в вход без PKCE."""
    store, redis = _store()
    key = RedisOAuthStateStore.key_for(state="s")
    redis.data[key] = json.dumps({"user_id": "user-1"})

    with pytest.raises(ValueError, match="missing"):
        await store.take(state="s")


@pytest.mark.parametrize("ttl", (0, -1))
def test_ttl_must_be_positive(ttl: int) -> None:
    with pytest.raises(ValueError, match="positive"):
        RedisOAuthStateStore(_Redis(), ttl_seconds=ttl)  # type: ignore[arg-type]
