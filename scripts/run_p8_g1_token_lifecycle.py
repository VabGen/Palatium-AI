#!/usr/bin/env python3
# scripts/run_p8_g1_token_lifecycle.py

r"""P8 G1: does a *real* SED bearer expiry reach the user as a typed auth signal?

The diagnosis matrix simulated ``sed_token_missing`` with a registry flag. This run
removes the flag: the SED bearer is stored in a real ``SedBearerStore`` with
``ttl_seconds = sed_exp_ttl_cap(...)`` under the harness-only ``EDMS_SED_BEARER_TTL_CAP=20``
(in-process, never written to ``env/``), the process waits past that TTL, and the EDMS
stub consults the store on every call — exactly the decision the API middleware makes in
``presentation/middleware/auth.py::_resolve_sed_bearer``.

Recorded per turn: the SSE frames the widget receives (names + short text), the tool calls
and their codes, and the answer. The point is the delta between "token present" and
"token expired" on the same question.

    uv run python scripts/run_p8_g1_token_lifecycle.py --wait-seconds 21

Nothing product-side is patched here: this is a measurement.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import logging
import sys
import time

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from run_p8_diagnosis import _prepare_settings  # noqa: E402
from scenario_ports import CallLedger  # noqa: E402
from scenario_stack import (  # noqa: E402
    ScenarioLLMFactory,
    build_scenario_stack,
)

if TYPE_CHECKING:
    from run_p8_diagnosis import SoftHopLogCapture

from palatium_ai.application.agents.evals.agent_p8.diagnosis import (  # noqa: E402
    P8_ME,
    P8Registry,
    build_fixtures,
    profile_seed,
)
from palatium_ai.core.config.settings import Settings  # noqa: E402
from palatium_ai.domain.content import ContentDocument  # noqa: E402
from palatium_ai.infrastructure.security.sed_bearer_store import (  # noqa: E402
    SedBearerStore,
    sed_exp_ttl_cap,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from redis.asyncio import Redis

    from palatium_ai.application.services.intent_service import IntentService

QUESTION = "кто я в СЭД?"


class _MemRedis:
    """Minimal async Redis double: ``SET ... EX`` + ZSET, the commands the store uses.

    Mirrors the ``_PUT_LUA`` contract (put + index prune + eviction + index TTL) because
    this harness has no Redis server; the store itself, its key layout and its TTL are the
    product's own code.
    """

    def __init__(self) -> None:
        self.kv: dict[str, tuple[str, float | None]] = {}
        self.zsets: dict[str, dict[str, float]] = {}
        self.zset_deadline: dict[str, float | None] = {}

    async def get(self, key: str) -> bytes | None:
        item = self.kv.get(key)
        if item is None:
            return None
        value, deadline = item
        if deadline is not None and deadline <= time.time():
            del self.kv[key]
            return None
        return value.encode()

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self.kv[key] = (value, time.time() + ex if ex is not None else None)
        return True

    async def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            removed += 1 if self.kv.pop(key, None) is not None else 0
            if self.zsets.pop(key, None) is not None:
                self.zset_deadline.pop(key, None)
                removed += 1
        return removed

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
            _, deadline = item
            if deadline is None:
                return -1
            remaining = int(deadline - time.time())
            if remaining <= 0:
                del self.kv[key]
                return -2
            return remaining
        if key in self.zsets:
            deadline = self.zset_deadline.get(key)
            if deadline is None:
                return -1
            remaining = int(deadline - time.time())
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
        bucket = self.zsets.get(key, {})
        ordered = sorted(bucket.items(), key=lambda item: item[1])
        stop = len(ordered) - 1 if end == -1 else end
        return [member.encode() for member, _ in ordered[start : stop + 1]]

    async def zrem(self, key: str, *members: str) -> int:
        bucket = self.zsets.get(key, {})
        removed = 0
        for member in members:
            if member in bucket:
                del bucket[member]
                removed += 1
        return removed

    async def zcard(self, key: str) -> int:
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
        await self.set(value_key, str(bearer), ex=ttl)
        await self.zadd(idx_key, {str(jti): float(score_s)})
        for member in await self.zrange(idx_key, 0, -1):
            name = member.decode()
            if await self.exists(f"{value_prefix}{subject}:{name}") == 0:
                await self.zrem(idx_key, name)
        while await self.zcard(idx_key) > int(max_s):
            oldest = await self.zrange(idx_key, 0, 0)
            if not oldest:
                break
            name = oldest[0].decode()
            await self.delete(f"{value_prefix}{subject}:{name}")
            await self.zrem(idx_key, name)
        max_ttl = ttl
        for member in await self.zrange(idx_key, 0, -1):
            member_ttl = await self.ttl(f"{value_prefix}{subject}:{member.decode()}")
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


@dataclass(slots=True)
class StoreBoundRegistry(P8Registry):
    """EDMS stub whose token state is the store's, not a flag.

    On every EDMS call it resolves ``(sub, jti)`` exactly like the API middleware: no
    bearer → the tool answers the way FastMCP does in production (a successful result
    carrying ``{"error": "sed_token_missing"}``).
    """

    bearer_store: SedBearerStore | None = None
    subject: str = ""
    jti: str = ""
    resolved_bearer_present: bool = False

    async def call_tool(
        self,
        server_name: str,
        tool_call: object,
        *,
        allow_unpinned: bool = False,
    ) -> Any:
        if server_name == "edms" and self.bearer_store is not None:
            token = await self.bearer_store.get(subject=self.subject, jti=self.jti)
            self.resolved_bearer_present = token is not None
            self.sed_mode = "valid" if token is not None else "expired"
        return await super().call_tool(server_name, tool_call, allow_unpinned=allow_unpinned)


def _sed_jwt(*, exp: int) -> str:
    """Synthetic unsigned SED JWT: only ``exp`` is read by ``sed_exp_ttl_cap``."""
    header = base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode()).rstrip(b"=")
    payload = base64.urlsafe_b64encode(json.dumps({"exp": exp, "sub": "p8-g1"}).encode()).rstrip(b"=")
    return f"{header.decode()}.{payload.decode()}.synthetic-signature"


@dataclass(slots=True)
class TurnRecord:
    label: str
    question: str
    bearer_present: bool
    events: list[dict[str, object]] = field(default_factory=list)
    answer_text: str = ""
    tool_calls: list[dict[str, object]] = field(default_factory=list)
    tool_errors: list[str] = field(default_factory=list)
    provenance: str = ""
    status: str = ""
    requires_review: bool = False
    llm_calls: int = 0
    token_total: int = 0
    wall_ms: int = 0
    error: str = ""

    def as_dict(self) -> dict[str, object]:
        counts: dict[str, int] = {}
        for event in self.events:
            name = str(event.get("event") or "")
            counts[name] = counts.get(name, 0) + 1
        return {
            "label": self.label,
            "question": self.question,
            "bearer_present": self.bearer_present,
            "event_counts": counts,
            "events": self.events,
            "answer_text": self.answer_text,
            "tool_calls": self.tool_calls,
            "tool_errors": self.tool_errors,
            "provenance": self.provenance,
            "status": self.status,
            "requires_review": self.requires_review,
            "llm_calls": self.llm_calls,
            "token_total": self.token_total,
            "wall_ms": self.wall_ms,
            "error": self.error,
        }


async def _stream(
    service: IntentService,
    *,
    text: str,
    thread_id: str,
    task_id: str,
) -> AsyncIterator[dict[str, object]]:
    async for event in service.process_stream(
        text,
        thread_id,
        task_id=task_id,
        user_id=P8_ME.user_id,
        org_id=P8_ME.org_id,
    ):
        yield event


def _event_record(event: dict[str, object]) -> dict[str, object]:
    name = str(event.get("event") or "")
    record: dict[str, object] = {"event": name}
    for key in ("text", "delta", "message"):
        raw = event.get(key)
        if isinstance(raw, str) and raw:
            record[key] = raw[:120]
    if name == "result":
        raw_result = event.get("result")
        if isinstance(raw_result, dict):
            record["result_keys"] = sorted(str(key) for key in raw_result)
    return record


async def _run_turn(
    *,
    service: IntentService,
    registry: StoreBoundRegistry,
    capture: SoftHopLogCapture,
    label: str,
    thread_id: str,
    task_id: str,
    bearer_present: bool,
) -> TurnRecord:
    started = time.perf_counter()
    record = TurnRecord(label=label, question=QUESTION, bearer_present=bearer_present)
    registry.reset_calls()
    result_payload: dict[str, object] = {}
    try:
        async for event in _stream(service, text=QUESTION, thread_id=thread_id, task_id=task_id):
            record.events.append(_event_record(event))
            if event.get("event") == "result":
                raw = event.get("result")
                result_payload = dict(raw) if isinstance(raw, dict) else {}
    except Exception as exc:  # noqa: BLE001 — a failed turn is a measurement, not a crash
        record.error = f"{type(exc).__name__}: {exc}"
    record.wall_ms = int((time.perf_counter() - started) * 1000)
    record.tool_calls = [
        {"tool": call.tool_name, "error_code": call.error_code, "is_error": call.is_error} for call in registry.p8_calls
    ]
    record.tool_errors = [call.error_code for call in registry.p8_calls if call.error_code]

    raw_output = result_payload.get("output")
    if isinstance(raw_output, dict):
        try:
            document = ContentDocument.model_validate(raw_output)
        except ValueError:
            document = None
        if document is not None:
            record.answer_text = document.plain_text()
            record.provenance = str(document.meta.provenance)
    record.status = str(result_payload.get("status") or "")
    record.requires_review = bool(result_payload.get("requires_review", False))

    hops = capture.for_task(task_id)
    if hops is not None:
        record.llm_calls = hops.llm_calls
        record.token_total = hops.token_total
    return record


async def _execute(settings: Settings, *, wait_seconds: float) -> dict[str, object] | int:
    cap = settings.mcp.edms_sed_bearer_ttl_cap
    if cap > 60:
        print(f"refusing to wait: EDMS_SED_BEARER_TTL_CAP={cap} (harness expects a short cap)", file=sys.stderr)
        return 2

    now = int(time.time())
    sed_jwt = _sed_jwt(exp=now + 1800)
    bind_ttl = sed_exp_ttl_cap(sed_jwt, fallback_ttl=cap)
    redis = _MemRedis()
    store = SedBearerStore(cast("Redis", redis))
    jti = f"g1-{uuid4().hex[:8]}"
    await store.put(subject=P8_ME.user_id, jti=jti, sed_bearer=sed_jwt, ttl_seconds=bind_ttl)
    stored = await store.get(subject=P8_ME.user_id, jti=jti)

    fixtures = await build_fixtures()
    registry = StoreBoundRegistry(
        me={
            "user_id": P8_ME.user_id,
            "firstName": P8_ME.first_name,
            "lastName": P8_ME.last_name,
            "middleName": P8_ME.middle_name,
            "displayName": P8_ME.display_name,
        },
        docs=fixtures.docs,
        bearer_store=store,
        subject=P8_ME.user_id,
        jti=jti,
    )
    ledger = CallLedger()
    factory = ScenarioLLMFactory(settings, ledger=ledger)
    stack = await build_scenario_stack(
        settings,
        ledger=ledger,
        user_id=P8_ME.user_id,
        org_id=P8_ME.org_id,
        profile=profile_seed(),
        mcp_registry=registry,
        attachment_service=fixtures.attachments,
        llm_factory=factory,
    )

    from run_p8_diagnosis import SoftHopLogCapture

    capture = SoftHopLogCapture()
    root = logging.getLogger()
    root.addHandler(capture)
    thread_id = f"p8-g1-{uuid4().hex[:8]}"
    turns: list[TurnRecord] = []
    try:
        turns.append(
            await _run_turn(
                service=stack.service,
                registry=registry,
                capture=capture,
                label="token_alive",
                thread_id=thread_id,
                task_id=f"g1-alive-{uuid4().hex[:6]}",
                bearer_present=True,
            )
        )
        wait = float(wait_seconds)
        print(f"waiting {wait:.1f}s for the {bind_ttl}s bearer TTL to expire …", file=sys.stderr)
        await asyncio.sleep(wait)
        after = await store.get(subject=P8_ME.user_id, jti=jti)
        turns.append(
            await _run_turn(
                service=stack.service,
                registry=registry,
                capture=capture,
                label="token_expired_same_thread",
                thread_id=thread_id,
                task_id=f"g1-expired-{uuid4().hex[:6]}",
                bearer_present=after is not None,
            )
        )
        fresh_thread = f"p8-g1-fresh-{uuid4().hex[:8]}"
        turns.append(
            await _run_turn(
                service=stack.service,
                registry=registry,
                capture=capture,
                label="token_expired_fresh_thread",
                thread_id=fresh_thread,
                task_id=f"g1-fresh-{uuid4().hex[:6]}",
                bearer_present=after is not None,
            )
        )
    finally:
        root.removeHandler(capture)

    payload = {
        "_synthetic": True,
        "source": "agent_p8_g1_token_lifecycle",
        "ttl_cap_seconds": cap,
        "bind_ttl_seconds": bind_ttl,
        "sed_exp_offset_seconds": 1800,
        "stored_immediately": stored is not None,
        "stored_after_wait": after is not None,
        "redis_ttl_after_wait": await redis.ttl(SedBearerStore.value_key(subject=P8_ME.user_id, jti=jti)),
        "thread_id": thread_id,
        "turns": [turn.as_dict() for turn in turns],
    }
    print(
        f"cap={cap}s bind_ttl={bind_ttl}s stored_now={payload['stored_immediately']} "
        f"stored_after_wait={payload['stored_after_wait']} redis_ttl={payload['redis_ttl_after_wait']}"
    )
    for turn in turns:
        names = [str(event.get("event")) for event in turn.events]
        print(
            f"\n== {turn.label}: bearer_present={turn.bearer_present} tools={[call['tool'] for call in turn.tool_calls]} "
            f"errors={turn.tool_errors} provenance={turn.provenance or '-'} review={turn.requires_review}"
        )
        print(f"   sse={names}")
        print(f"   answer={turn.answer_text!r}")
    return payload


def _write_report(payload: dict[str, object], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nwrote {out}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path("env/.env"))
    parser.add_argument("--wait-seconds", type=float, default=21.0)
    parser.add_argument("--write-json", type=Path, default=Path("tests/fixtures/agent_p8/g1_token_lifecycle.json"))
    args = parser.parse_args(argv)
    settings = _prepare_settings(args.env_file.resolve())
    payload = asyncio.run(_execute(settings, wait_seconds=args.wait_seconds))
    if isinstance(payload, int):
        return payload
    _write_report(payload, args.write_json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
