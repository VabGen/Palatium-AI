"""I2a: SedBearerStore {sub}:{jti} + ZSET index (in-memory Redis stand-in)."""

from __future__ import annotations

import time

from typing import Any

import pytest

from palatium_ai.infrastructure.security.sed_bearer_store import SedBearerStore, sed_exp_ttl_cap


class _MemRedis:
    """Minimal async Redis for store unit tests (supports eval + zset + pipeline)."""

    def __init__(self) -> None:
        self.kv: dict[str, tuple[str, float | None]] = {}
        self.zsets: dict[str, dict[str, float]] = {}
        self.zset_deadline: dict[str, float | None] = {}

    async def get(self, key: str) -> bytes | None:
        item = self.kv.get(key)
        if item is None:
            return None
        value, exp = item
        if exp is not None and exp <= time.time():
            del self.kv[key]
            return None
        return value.encode()

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        deadline = time.time() + ex if ex is not None else None
        self.kv[key] = (value, deadline)
        return True

    async def delete(self, *keys: str) -> int:
        n = 0
        for key in keys:
            if key in self.kv:
                del self.kv[key]
                n += 1
            if key in self.zsets:
                del self.zsets[key]
                self.zset_deadline.pop(key, None)
                n += 1
        return n

    async def exists(self, key: str) -> int:
        return 1 if await self.get(key) is not None else 0

    async def expire(self, key: str, ttl: int) -> bool:
        deadline = time.time() + ttl
        if key in self.kv:
            value, _ = self.kv[key]
            self.kv[key] = (value, deadline)
            return True
        if key in self.zsets:
            self.zset_deadline[key] = deadline
            return True
        return False

    async def ttl(self, key: str) -> int:
        item = self.kv.get(key)
        if item is not None:
            _, exp = item
            if exp is None:
                return -1
            remaining = int(exp - time.time())
            if remaining <= 0:
                del self.kv[key]
                return -2
            return remaining
        if key in self.zsets:
            exp = self.zset_deadline.get(key)
            if exp is None:
                return -1
            remaining = int(exp - time.time())
            if remaining <= 0:
                del self.zsets[key]
                self.zset_deadline.pop(key, None)
                return -2
            return remaining
        return -2

    async def zadd(self, key: str, mapping: dict[str, float]) -> int:
        bucket = self.zsets.setdefault(key, {})
        for member, score in mapping.items():
            bucket[member] = float(score)
        return len(mapping)

    async def zrange(self, key: str, start: int, end: int) -> list[bytes]:
        if await self.ttl(key) == -2 and key not in self.zsets:
            return []
        bucket = self.zsets.get(key, {})
        ordered = sorted(bucket.items(), key=lambda item: item[1])
        if end == -1:
            end = len(ordered) - 1
        slice_ = ordered[start : end + 1]
        return [member.encode() for member, _ in slice_]

    async def zrem(self, key: str, *members: str) -> int:
        bucket = self.zsets.get(key, {})
        n = 0
        for member in members:
            if member in bucket:
                del bucket[member]
                n += 1
        return n

    async def zcard(self, key: str) -> int:
        if await self.ttl(key) == -2 and key not in self.zsets:
            return 0
        return len(self.zsets.get(key, {}))

    def pipeline(self) -> _MemPipeline:
        return _MemPipeline(self)

    async def eval(self, script: str, numkeys: int, *args: Any) -> int:
        del script
        keys = list(args[:numkeys])
        argv = list(args[numkeys:])
        value_key, idx_key = keys[0], keys[1]
        bearer, ttl_s, jti, score_s, max_s, value_prefix, subject = argv
        ttl = int(ttl_s)
        score = float(score_s)
        max_sessions = int(max_s)
        await self.set(value_key, str(bearer), ex=ttl)
        await self.zadd(idx_key, {str(jti): score})
        members = await self.zrange(idx_key, 0, -1)
        for member_b in members:
            member = member_b.decode()
            vk = f"{value_prefix}{subject}:{member}"
            if await self.exists(vk) == 0:
                await self.zrem(idx_key, member)
        while await self.zcard(idx_key) > max_sessions:
            oldest = await self.zrange(idx_key, 0, 0)
            if not oldest:
                break
            ojti = oldest[0].decode()
            await self.delete(f"{value_prefix}{subject}:{ojti}")
            await self.zrem(idx_key, ojti)
        max_ttl = ttl
        for member_b in await self.zrange(idx_key, 0, -1):
            member = member_b.decode()
            member_ttl = await self.ttl(f"{value_prefix}{subject}:{member}")
            if member_ttl > max_ttl:
                max_ttl = member_ttl
        if max_ttl > 0:
            await self.expire(idx_key, max_ttl)
        return 1


class _MemPipeline:
    def __init__(self, redis: _MemRedis) -> None:
        self._redis = redis
        self._ops: list[tuple[str, tuple[Any, ...]]] = []

    def delete(self, *keys: str) -> _MemPipeline:
        self._ops.append(("delete", keys))
        return self

    def zrem(self, key: str, *members: str) -> _MemPipeline:
        self._ops.append(("zrem", (key, *members)))
        return self

    async def execute(self) -> list[Any]:
        results: list[Any] = []
        for op, args in self._ops:
            if op == "delete":
                results.append(await self._redis.delete(*args))
            elif op == "zrem":
                results.append(await self._redis.zrem(args[0], *args[1:]))
        self._ops.clear()
        return results


@pytest.mark.asyncio()
async def test_two_tabs_independent_bearers() -> None:
    store = SedBearerStore(_MemRedis())  # type: ignore[arg-type]
    await store.put(subject="alice", jti="j1", sed_bearer="bearer-a", ttl_seconds=60, now=1.0)
    await store.put(subject="alice", jti="j2", sed_bearer="bearer-b", ttl_seconds=60, now=2.0)
    assert await store.get(subject="alice", jti="j1") == "bearer-a"
    assert await store.get(subject="alice", jti="j2") == "bearer-b"
    assert await store.get(subject="alice", jti="missing") is None


@pytest.mark.asyncio()
async def test_max_five_evicts_oldest() -> None:
    redis = _MemRedis()
    store = SedBearerStore(redis, max_sessions=5)  # type: ignore[arg-type]
    for i in range(6):
        await store.put(
            subject="alice",
            jti=f"j{i}",
            sed_bearer=f"b{i}",
            ttl_seconds=60,
            now=float(i),
        )
    assert await store.get(subject="alice", jti="j0") is None
    for i in range(1, 6):
        assert await store.get(subject="alice", jti=f"j{i}") == f"b{i}"
    members = await redis.zrange(SedBearerStore.index_key(subject="alice"), 0, -1)
    assert [m.decode() for m in members] == ["j1", "j2", "j3", "j4", "j5"]


@pytest.mark.asyncio()
async def test_put_prunes_expired_index_members() -> None:
    redis = _MemRedis()
    store = SedBearerStore(redis)  # type: ignore[arg-type]
    await store.put(subject="alice", jti="old", sed_bearer="b-old", ttl_seconds=60, now=1.0)
    # Simulate value expiry while index member remains.
    del redis.kv[SedBearerStore.value_key(subject="alice", jti="old")]
    await store.put(subject="alice", jti="new", sed_bearer="b-new", ttl_seconds=60, now=2.0)
    members = await redis.zrange(SedBearerStore.index_key(subject="alice"), 0, -1)
    assert [m.decode() for m in members] == ["new"]


@pytest.mark.asyncio()
async def test_delete_and_delete_all() -> None:
    store = SedBearerStore(_MemRedis())  # type: ignore[arg-type]
    await store.put(subject="alice", jti="j1", sed_bearer="a", ttl_seconds=60, now=1.0)
    await store.put(subject="alice", jti="j2", sed_bearer="b", ttl_seconds=60, now=2.0)
    await store.delete(subject="alice", jti="j1")
    assert await store.get(subject="alice", jti="j1") is None
    assert await store.get(subject="alice", jti="j2") == "b"
    await store.delete_all(subject="alice")
    assert await store.get(subject="alice", jti="j2") is None


def test_sed_exp_ttl_cap_expired_returns_zero() -> None:
    now = 1_700_000_000
    payload = {"exp": now - 10}
    import base64
    import json

    seg = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    token = f"h.{seg}.s"
    assert sed_exp_ttl_cap(token, fallback_ttl=900, now=now) == 0
    assert sed_exp_ttl_cap(token, fallback_ttl=900, now=now - 100) == 90


@pytest.mark.asyncio()
async def test_index_ttl_tracks_max_value_ttl_not_forever() -> None:
    redis = _MemRedis()
    store = SedBearerStore(redis)  # type: ignore[arg-type]
    await store.put(subject="alice", jti="long", sed_bearer="b-long", ttl_seconds=120, now=1.0)
    await store.put(subject="alice", jti="short", sed_bearer="b-short", ttl_seconds=30, now=2.0)
    idx = SedBearerStore.index_key(subject="alice")
    idx_ttl = await redis.ttl(idx)
    long_ttl = await redis.ttl(SedBearerStore.value_key(subject="alice", jti="long"))
    # Short put must not shrink the index below the longest live value (±1s clock skew).
    assert 110 <= idx_ttl <= 120
    assert abs(idx_ttl - long_ttl) <= 1
    # Inactive subject: when max value TTL elapses, index expires too (not permanent).
    redis.zset_deadline[idx] = time.time() - 1
    assert await redis.ttl(idx) == -2
    assert idx not in redis.zsets
