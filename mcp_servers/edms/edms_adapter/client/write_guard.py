# mcp_servers/edms/edms_adapter/client/write_guard.py

"""Idempotency + success fencing for SED write tools (W3)."""

from __future__ import annotations

import asyncio

from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any

from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError

_MAX_ENTRIES = 256


class WriteIdempotencyGate:
    """In-process fence: identical write key returns the first settled result."""

    def __init__(self, *, max_entries: int = _MAX_ENTRIES) -> None:
        self._max = max_entries
        self._lock = asyncio.Lock()
        self._results: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._inflight: dict[str, asyncio.Future[dict[str, Any]]] = {}

    def clear(self) -> None:
        """Drop cache (tests)."""
        self._results.clear()
        self._inflight.clear()

    async def run(
        self,
        key: str,
        operation: Callable[[], Awaitable[dict[str, Any]]],
    ) -> dict[str, Any]:
        """Execute ``operation`` once per key; concurrent waiters share the Future."""
        async with self._lock:
            cached = self._results.get(key)
            if cached is not None:
                replay = dict(cached)
                replay["idempotent_replay"] = True
                return replay
            existing = self._inflight.get(key)
            if existing is not None:
                waiter = existing
            else:
                loop = asyncio.get_running_loop()
                waiter = loop.create_future()
                self._inflight[key] = waiter

        if existing is not None:
            return await waiter

        try:
            result = await operation()
        except Exception as exc:
            async with self._lock:
                self._inflight.pop(key, None)
                if not waiter.done():
                    waiter.set_exception(exc)
            raise

        async with self._lock:
            self._inflight.pop(key, None)
            self._results[key] = dict(result)
            self._results.move_to_end(key)
            while len(self._results) > self._max:
                self._results.popitem(last=False)
            if not waiter.done():
                waiter.set_result(dict(result))
        return dict(result)


def archive_idempotency_key(
    *,
    document_id: str,
    idempotency_key: str = "",
    actor_user_id: str = "",
) -> str:
    """Stable key for archive writes (actor-scoped; Host may pass HITL card id).

    Actor is required in the key so one user's successful write is never replayed
    into another user's request (W4 no cross-user cache).
    """
    actor = actor_user_id.strip() or "anonymous"
    extra = idempotency_key.strip()
    if extra:
        return f"archive:{actor}:{document_id}:{extra}"
    return f"archive:{actor}:{document_id}"


def correspondent_create_idempotency_key(
    *,
    name: str,
    code: str,
    idempotency_key: str = "",
    actor_user_id: str = "",
) -> str:
    """Stable key for correspondent create (actor-scoped; HITL card id preferred)."""
    actor = actor_user_id.strip() or "anonymous"
    extra = idempotency_key.strip()
    base = f"corr-create:{actor}:{code.strip().lower()}:{name.strip().lower()}"
    if extra:
        return f"{base}:{extra}"
    return base


def document_create_idempotency_key(
    *,
    profile_id: str,
    short_summary: str = "",
    correspondent_id: str = "",
    idempotency_key: str = "",
    actor_user_id: str = "",
) -> str:
    """Stable key for draft document create (actor-scoped; HITL card id preferred)."""
    actor = actor_user_id.strip() or "anonymous"
    extra = idempotency_key.strip()
    base = (
        f"doc-create:{actor}:{profile_id.strip().lower()}:{correspondent_id.strip().lower()}:{short_summary.strip().lower()[:64]}"
    )
    if extra:
        return f"{base}:{extra}"
    return base


def assert_write_http_ok(status_code: int) -> None:
    """Fail-closed: never treat non-2xx as write success."""
    if 200 <= status_code < 300:
        return
    raise EdmsClientError(
        code="sed_write_not_ok",
        message=f"SED write returned HTTP {status_code}",
        hint="Do not assume the SED write succeeded",
        status_code=status_code,
    )


def attachment_upload_idempotency_key(
    *,
    document_id: str,
    filename: str,
    content_sha16: str,
    idempotency_key: str = "",
    actor_user_id: str = "",
) -> str:
    """Stable key for attachment upload (actor + doc + name + content hash)."""
    actor = actor_user_id.strip() or "anonymous"
    extra = idempotency_key.strip()
    base = f"att-upload:{actor}:{document_id.strip().lower()}:{filename.strip().lower()}:{content_sha16.strip().lower()}"
    if extra:
        return f"{base}:{extra}"
    return base


ARCHIVE_IDEMPOTENCY = WriteIdempotencyGate()
CORRESPONDENT_CREATE_IDEMPOTENCY = WriteIdempotencyGate()
DOCUMENT_CREATE_IDEMPOTENCY = WriteIdempotencyGate()
ATTACHMENT_UPLOAD_IDEMPOTENCY = WriteIdempotencyGate()
DOCUMENT_REGISTER_IDEMPOTENCY = WriteIdempotencyGate()
DOCUMENT_FREE_REGISTER_IDEMPOTENCY = WriteIdempotencyGate()
BPMN_START_BEFORE_IDEMPOTENCY = WriteIdempotencyGate()
BPMN_START_AFTER_IDEMPOTENCY = WriteIdempotencyGate()


def document_register_idempotency_key(
    *,
    document_id: str,
    process_id: str,
    employee_id: str,
    idempotency_key: str = "",
    actor_user_id: str = "",
) -> str:
    """Stable key for process registration (actor + doc + process + employee)."""
    actor = actor_user_id.strip() or "anonymous"
    extra = idempotency_key.strip()
    base = f"doc-register:{actor}:{document_id.strip().lower()}:{process_id.strip().lower()}:{employee_id.strip().lower()}"
    if extra:
        return f"{base}:{extra}"
    return base


def document_free_register_idempotency_key(
    *,
    document_id: str,
    process_id: str,
    employee_id: str,
    reg_num: str,
    use_reserve_reg_num: bool,
    idempotency_key: str = "",
    actor_user_id: str = "",
) -> str:
    """Stable key for free registration (includes reg number / reserve flag)."""
    actor = actor_user_id.strip() or "anonymous"
    extra = idempotency_key.strip()
    reserve = "reserve" if use_reserve_reg_num else "explicit"
    num = reg_num.strip().lower() or reserve
    base = f"doc-free-reg:{actor}:{document_id.strip().lower()}:{process_id.strip().lower()}:{employee_id.strip().lower()}:{num}"
    if extra:
        return f"{base}:{extra}"
    return base


def bpmn_start_before_idempotency_key(
    *,
    document_id: str,
    process_id: str,
    activity_id: str,
    employee_ids: str = "",
    idempotency_key: str = "",
    actor_user_id: str = "",
) -> str:
    """Stable key for BPMN start-before (actor + doc + process + activity + employees)."""
    return _bpmn_start_move_idempotency_key(
        kind="before",
        document_id=document_id,
        process_id=process_id,
        activity_id=activity_id,
        employee_ids=employee_ids,
        idempotency_key=idempotency_key,
        actor_user_id=actor_user_id,
    )


def bpmn_start_after_idempotency_key(
    *,
    document_id: str,
    process_id: str,
    activity_id: str,
    employee_ids: str = "",
    idempotency_key: str = "",
    actor_user_id: str = "",
) -> str:
    """Stable key for BPMN start-after (actor + doc + process + activity + employees)."""
    return _bpmn_start_move_idempotency_key(
        kind="after",
        document_id=document_id,
        process_id=process_id,
        activity_id=activity_id,
        employee_ids=employee_ids,
        idempotency_key=idempotency_key,
        actor_user_id=actor_user_id,
    )


def _bpmn_start_move_idempotency_key(
    *,
    kind: str,
    document_id: str,
    process_id: str,
    activity_id: str,
    employee_ids: str = "",
    idempotency_key: str = "",
    actor_user_id: str = "",
) -> str:
    actor = actor_user_id.strip() or "anonymous"
    extra = idempotency_key.strip()
    emps = employee_ids.strip().lower() or "-"
    base = (
        f"bpmn-start-{kind}:{actor}:{document_id.strip().lower()}:"
        f"{process_id.strip().lower()}:{activity_id.strip().lower()}:{emps}"
    )
    if extra:
        return f"{base}:{extra}"
    return base
