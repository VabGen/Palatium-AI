# src/palatium_ai/infrastructure/security/sed_bearer_store.py

"""Server-side Канцлер access bearer bound to Palatium ``sub`` + ``jti`` (ADR 0031 / I2a)."""

from __future__ import annotations

import base64
import json
import time

from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from redis.asyncio import Redis

_KEY_PREFIX: Final[str] = "edms:sed_bearer:"
_IDX_PREFIX: Final[str] = "edms:sed_bearer_idx:"
_MAX_SESSIONS_PER_SUB: Final[int] = 5

# Atomic put + index maintain + prune + eviction (same Redis.eval pattern as HITL store).
# KEYS[1]=value_key KEYS[2]=idx_key
# ARGV: bearer, ttl, jti, score, max_sessions, value_prefix, subject
_PUT_LUA = """
local value_key = KEYS[1]
local idx_key = KEYS[2]
local bearer = ARGV[1]
local ttl = tonumber(ARGV[2])
local jti = ARGV[3]
local score = tonumber(ARGV[4])
local max_sessions = tonumber(ARGV[5])
local value_prefix = ARGV[6]
local subject = ARGV[7]

redis.call('SET', value_key, bearer, 'EX', ttl)
redis.call('ZADD', idx_key, score, jti)

local members = redis.call('ZRANGE', idx_key, 0, -1)
for _, member in ipairs(members) do
  local vk = value_prefix .. subject .. ':' .. member
  if redis.call('EXISTS', vk) == 0 then
    redis.call('ZREM', idx_key, member)
  end
end

while redis.call('ZCARD', idx_key) > max_sessions do
  local oldest = redis.call('ZRANGE', idx_key, 0, 0)
  if (#oldest == 0) then
    break
  end
  local ojti = oldest[1]
  redis.call('DEL', value_prefix .. subject .. ':' .. ojti)
  redis.call('ZREM', idx_key, ojti)
end

-- Index TTL >= max remaining value TTL so inactive subjects do not keep a
-- permanent ZSET after all session keys expire.
local max_ttl = ttl
local survivors = redis.call('ZRANGE', idx_key, 0, -1)
for _, member in ipairs(survivors) do
  local vk = value_prefix .. subject .. ':' .. member
  local member_ttl = redis.call('TTL', vk)
  if member_ttl > max_ttl then
    max_ttl = member_ttl
  end
end
if max_ttl > 0 then
  redis.call('EXPIRE', idx_key, max_ttl)
end
return 1
"""


class SedBearerStore:
    """Redis map ``edms:sed_bearer:{sub}:{jti}`` + ZSET index (never log values)."""

    def __init__(self, redis_client: Redis, *, max_sessions: int = _MAX_SESSIONS_PER_SUB) -> None:
        self._redis = redis_client
        self._max_sessions = max(1, int(max_sessions))

    @staticmethod
    def value_key(*, subject: str, jti: str) -> str:
        """Canonical Redis key for one session binding."""
        return f"{_KEY_PREFIX}{subject.strip()}:{jti.strip()}"

    @staticmethod
    def index_key(*, subject: str) -> str:
        """ZSET of jti members for one subject (score = put time)."""
        return f"{_IDX_PREFIX}{subject.strip()}"

    async def put(
        self,
        *,
        subject: str,
        jti: str,
        sed_bearer: str,
        ttl_seconds: int,
        now: float | None = None,
    ) -> None:
        """Bind SED bearer to ``(sub, jti)`` with TTL; enforce max sessions atomically."""
        sub = subject.strip()
        token_id = jti.strip()
        token = sed_bearer.strip()
        if not sub or not token_id or not token:
            raise ValueError("subject, jti, and sed_bearer are required")
        ttl = int(ttl_seconds)
        if ttl <= 0:
            raise ValueError("ttl_seconds must be positive")
        score = float(time.time() if now is None else now)
        await self._redis.eval(
            _PUT_LUA,
            2,
            self.value_key(subject=sub, jti=token_id),
            self.index_key(subject=sub),
            token,
            str(ttl),
            token_id,
            str(score),
            str(self._max_sessions),
            _KEY_PREFIX,
            sub,
        )

    async def get(self, *, subject: str, jti: str) -> str | None:
        """Exact ``(sub, jti)`` lookup — no fallback to another session of the same sub."""
        sub = subject.strip()
        token_id = jti.strip()
        if not sub or not token_id:
            return None
        raw = await self._redis.get(self.value_key(subject=sub, jti=token_id))
        if raw is None:
            return None
        text = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
        cleaned = text.strip()
        return cleaned or None

    async def delete(self, *, subject: str, jti: str) -> None:
        """Remove one session binding and its index member."""
        sub = subject.strip()
        token_id = jti.strip()
        if not sub or not token_id:
            return
        pipe = self._redis.pipeline()
        pipe.delete(self.value_key(subject=sub, jti=token_id))
        pipe.zrem(self.index_key(subject=sub), token_id)
        await pipe.execute()

    async def delete_all(self, *, subject: str) -> None:
        """Drop every session for ``subject`` (actor fence / internal cleanup)."""
        sub = subject.strip()
        if not sub:
            return
        idx = self.index_key(subject=sub)
        members = await self._redis.zrange(idx, 0, -1)
        pipe = self._redis.pipeline()
        for member in members:
            jti = member.decode("utf-8") if isinstance(member, bytes) else str(member)
            pipe.delete(self.value_key(subject=sub, jti=jti))
        pipe.delete(idx)
        await pipe.execute()


def sed_exp_ttl_cap(sed_bearer: str, *, fallback_ttl: int, now: int | None = None) -> int:
    """TTL seconds capped by SED ``exp``; ``0`` when expired or unreadable with no fallback left.

    Callers must refuse store.put when the result is ``<= 0``.
    """
    clock = int(time.time()) if now is None else now
    cap = max(0, int(fallback_ttl))
    try:
        parts = sed_bearer.strip().split(".")
        if len(parts) < 2:
            return cap
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        exp = payload.get("exp")
        if not isinstance(exp, (int, float)):
            return cap
        remaining = int(exp) - clock
        if remaining <= 0:
            return 0
        if cap <= 0:
            return remaining
        return min(cap, remaining)
    except ValueError, json.JSONDecodeError, UnicodeError:
        return cap
