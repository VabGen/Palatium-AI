# tests/unit/test_memory_forget_scratchpad_fanout.py

"""``forget_memory`` fan-out (060): which pads lose a pin, and what happens when a pad is lost.

The audit repro (``tests/unit/test_repro_memory_forget_pins.py``) proves the happy path —
a user-scoped forget reaches the owner's other threads. This file pins the boundaries
that make the fan-out safe:

* a *thread-scoped* forget must not delete notes in other conversations (over-deletion is
  irreversible and nobody approved it);
* a pin about a different subject survives in every thread;
* the requesting thread is purged even when no session row names it (unregistered thread);
* a failed pad or a failed enumeration degrades to the requesting thread, is logged, and
  never turns a committed forget into a failure;
* the bounded fan-out announces truncation instead of reporting a silent partial purge.
"""

from __future__ import annotations

from typing import NamedTuple

import pytest

from structlog.testing import capture_logs

from palatium_ai.application.services.hitl_service import HitlService
from palatium_ai.application.services.memory_forget_service import MemoryForgetService
from palatium_ai.application.services.session_scratchpad import SessionScratchpadService
from palatium_ai.application.services.session_service import SessionService
from palatium_ai.domain.memory.clear_payload import MAX_CLEAR_THREADS
from palatium_ai.domain.memory.namespaces import thread_namespace, user_namespace
from palatium_ai.domain.memory.scratchpad import ScratchpadSlot, SessionScratchpad
from palatium_ai.infrastructure.hitl.memory_store import InMemoryHitlCardStore
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort
from tests.conftest import make_platform_mcp_registry

pytestmark = pytest.mark.asyncio()

_USER = "fanout-user"
_ORG = "fanout-org"
_THREAD_A = "fanout-a"
_THREAD_B = "fanout-b"
_THREAD_C = "fanout-c"
_SUBJECT = "deploy port is 5432"
_ENTRY_KEY = "deploy-port"


class _UserThreads:
    """``SessionStore`` duck: the fan-out only asks which threads the owner has."""

    def __init__(self, thread_ids: tuple[str, ...] = (), *, error: Exception | None = None) -> None:
        self._thread_ids = thread_ids
        self._error = error
        self.calls: list[tuple[str, int]] = []

    async def list_thread_ids(self, *, user_id: str, limit: int = MAX_CLEAR_THREADS) -> list[str]:
        self.calls.append((user_id, limit))
        if self._error is not None:
            raise self._error
        return list(self._thread_ids)[:limit]


class _OnePadFails(SessionScratchpadService):
    """One thread's pad raises; every other pad must still be purged."""

    def __init__(self, port: InMemoryMemoryPort, *, failing_thread: str) -> None:
        super().__init__(port)
        self._failing_thread = failing_thread

    async def forget_matching(self, *, thread_id: str, subject: str, user_id: str | None = None) -> tuple[str, ...]:
        if thread_id == self._failing_thread:
            msg = "pad unavailable"
            raise RuntimeError(msg)
        return await super().forget_matching(thread_id=thread_id, subject=subject, user_id=user_id)


class _Stack(NamedTuple):
    service: MemoryForgetService
    scratchpad: SessionScratchpadService
    port: InMemoryMemoryPort
    threads: _UserThreads


def _stack(
    *,
    threads: tuple[str, ...] = (),
    error: Exception | None = None,
    session_service: bool = True,
    scratchpad: SessionScratchpadService | None = None,
    port: InMemoryMemoryPort | None = None,
) -> _Stack:
    if port is None:
        port = InMemoryMemoryPort()
    pad = scratchpad if scratchpad is not None else SessionScratchpadService(port)
    listing = _UserThreads(threads, error=error)
    service = MemoryForgetService(
        hitl_service=HitlService(InMemoryHitlCardStore(), signing_secret="unit-test-hitl-hmac-key-32bytes!!"),
        mcp_registry=make_platform_mcp_registry(memory_port=port),
        memory_port=port,
        scratchpad=pad,
        session_service=SessionService(listing) if session_service else None,  # type: ignore[arg-type]
    )
    return _Stack(service=service, scratchpad=pad, port=port, threads=listing)


async def _seed_entry(
    port: InMemoryMemoryPort,
    *,
    text: str = "Deploy port is 5432",
    namespace: tuple[str, ...] | None = None,
) -> None:
    await port.put(
        namespace=namespace if namespace is not None else user_namespace(_USER),
        key=_ENTRY_KEY,
        value={"text": text, "user_id": _USER, "confidence": 1.0},
    )


async def _pin(scratchpad: SessionScratchpadService, thread_id: str, *texts: str) -> None:
    await scratchpad.save(
        SessionScratchpad(
            thread_id=thread_id,
            slots=tuple(ScratchpadSlot(key=f"pin-{index}", text=text) for index, text in enumerate(texts)),
        ),
        user_id=_USER,
    )


async def _pinned_texts(scratchpad: SessionScratchpadService, thread_id: str) -> tuple[str, ...]:
    pad = await scratchpad.load(thread_id=thread_id, user_id=_USER)
    return tuple(slot.text for slot in pad.slots)


async def _forget(
    service: MemoryForgetService,
    *,
    thread_id: str = _THREAD_A,
    namespace_kind: str = "user",
    scope_id: str | None = None,
    org_id: str | None = None,
) -> dict[str, object]:
    card = await service.request_forget(
        thread_id=thread_id,
        owner_user_id=_USER,
        org_id=org_id if org_id is not None else _ORG,
        namespace_kind=namespace_kind,
        scope_id=scope_id if scope_id is not None else (thread_id if namespace_kind == "thread" else _USER),
        entry_key=_ENTRY_KEY,
    )
    return await service.execute_after_approval(task_id=card.task_id)


async def test_a_user_scoped_forget_purges_every_pad_of_the_owner() -> None:
    stack = _stack(threads=(_THREAD_A, _THREAD_B, _THREAD_C))
    await _seed_entry(stack.port)
    for thread_id in (_THREAD_A, _THREAD_B, _THREAD_C):
        await _pin(stack.scratchpad, thread_id, _SUBJECT)

    outcome = await _forget(stack.service)

    for thread_id in (_THREAD_A, _THREAD_B, _THREAD_C):
        assert await _pinned_texts(stack.scratchpad, thread_id) == ()
    assert outcome["scratchpad_cleared"] == 3
    # One enumeration for the whole fan-out, asked with the owner id and the clear cap.
    assert stack.threads.calls == [(_USER, MAX_CLEAR_THREADS)]


async def test_a_pin_about_a_different_subject_survives_the_fan_out() -> None:
    stack = _stack(threads=(_THREAD_A, _THREAD_B))
    await _seed_entry(stack.port)
    await _pin(stack.scratchpad, _THREAD_A, _SUBJECT, "office is on the third floor")
    await _pin(stack.scratchpad, _THREAD_B, "office is on the third floor")

    await _forget(stack.service)

    assert await _pinned_texts(stack.scratchpad, _THREAD_A) == ("office is on the third floor",)
    assert await _pinned_texts(stack.scratchpad, _THREAD_B) == ("office is on the third floor",)


async def test_a_thread_scoped_forget_leaves_other_conversations_untouched() -> None:
    """A thread entry is local by definition — deleting a neighbour's note is not asked."""
    stack = _stack(threads=(_THREAD_A, _THREAD_B))
    await _seed_entry(stack.port, namespace=thread_namespace(_THREAD_A))
    await _pin(stack.scratchpad, _THREAD_A, _SUBJECT)
    await _pin(stack.scratchpad, _THREAD_B, _SUBJECT)

    await _forget(stack.service, namespace_kind="thread", thread_id=_THREAD_A)

    assert await _pinned_texts(stack.scratchpad, _THREAD_A) == ()
    assert await _pinned_texts(stack.scratchpad, _THREAD_B) == (_SUBJECT,)
    # No enumeration at all: thread scope cannot reach another thread.
    assert stack.threads.calls == []


async def test_the_requesting_thread_is_purged_even_when_no_session_row_names_it() -> None:
    stack = _stack(threads=(_THREAD_B,))
    await _seed_entry(stack.port)
    await _pin(stack.scratchpad, _THREAD_A, _SUBJECT)
    await _pin(stack.scratchpad, _THREAD_B, _SUBJECT)

    await _forget(stack.service)

    assert await _pinned_texts(stack.scratchpad, _THREAD_A) == ()
    assert await _pinned_texts(stack.scratchpad, _THREAD_B) == ()


async def test_an_enumeration_failure_degrades_to_the_requesting_thread_and_is_logged() -> None:
    stack = _stack(threads=(_THREAD_B,), error=RuntimeError("sessions unavailable"))
    await _seed_entry(stack.port)
    await _pin(stack.scratchpad, _THREAD_A, _SUBJECT)
    await _pin(stack.scratchpad, _THREAD_B, _SUBJECT)

    with capture_logs() as logs:
        outcome = await _forget(stack.service)

    assert await _pinned_texts(stack.scratchpad, _THREAD_A) == ()
    # The pad that the failed enumeration could not name is left for retention — but the
    # loss is on the record, not silent.
    assert await _pinned_texts(stack.scratchpad, _THREAD_B) == (_SUBJECT,)
    assert outcome["scratchpad_cleared"] == 1
    failed = [entry for entry in logs if entry.get("event") == "memory_forget.thread_enumeration_failed"]
    assert len(failed) == 1
    assert failed[0]["thread_id"] == _THREAD_A
    assert "sessions unavailable" in str(failed[0]["error"])


async def test_without_a_session_service_the_requesting_pad_is_still_purged() -> None:
    """Legacy construction (no enumerator): same-thread purge, never a failed forget."""
    stack = _stack(threads=(_THREAD_A, _THREAD_B), session_service=False)
    await _seed_entry(stack.port)
    await _pin(stack.scratchpad, _THREAD_A, _SUBJECT)
    await _pin(stack.scratchpad, _THREAD_B, _SUBJECT)

    outcome = await _forget(stack.service)

    assert await _pinned_texts(stack.scratchpad, _THREAD_A) == ()
    assert await _pinned_texts(stack.scratchpad, _THREAD_B) == (_SUBJECT,)
    assert outcome["scratchpad_cleared"] == 1


async def test_one_failing_pad_does_not_stop_the_other_pads() -> None:
    port = InMemoryMemoryPort()
    scratchpad = _OnePadFails(port, failing_thread=_THREAD_B)
    stack = _stack(threads=(_THREAD_A, _THREAD_B, _THREAD_C), scratchpad=scratchpad, port=port)
    await _seed_entry(stack.port)
    for thread_id in (_THREAD_A, _THREAD_B, _THREAD_C):
        await _pin(scratchpad, thread_id, _SUBJECT)

    with capture_logs() as logs:
        outcome = await _forget(stack.service)

    assert await _pinned_texts(scratchpad, _THREAD_A) == ()
    assert await _pinned_texts(scratchpad, _THREAD_B) == (_SUBJECT,)
    assert await _pinned_texts(scratchpad, _THREAD_C) == ()
    assert outcome["scratchpad_cleared"] == 2
    failed = [entry for entry in logs if entry.get("event") == "memory_forget.scratchpad_clear_failed"]
    assert [entry["thread_id"] for entry in failed] == [_THREAD_B]


async def test_a_truncated_enumeration_is_logged_as_an_ops_signal() -> None:
    overflow = tuple(f"bulk-{index}" for index in range(MAX_CLEAR_THREADS))
    stack = _stack(threads=overflow)
    await _seed_entry(stack.port)
    await _pin(stack.scratchpad, _THREAD_A, _SUBJECT)

    with capture_logs() as logs:
        await _forget(stack.service)

    assert await _pinned_texts(stack.scratchpad, _THREAD_A) == ()
    truncated = [entry for entry in logs if entry.get("event") == "memory_forget.threads_truncated"]
    assert len(truncated) == 1
    assert truncated[0]["limit"] == MAX_CLEAR_THREADS
