# tests/unit/test_repro_memory_forget_pins.py

"""Repro (2026-11-27 audit), now green: ``forget_memory`` purges pins in every thread.

``MemoryForgetService._clear_thread_cache`` used to call ``scratchpad.forget_matching``
with ``payload.thread_id`` only — the thread where the forget was requested. The
scratchpad is thread-scoped, so the same user's *other* threads kept a pin that
re-injects the forgotten fact ahead of durable memory (pins outrank every hit). The user
asked to forget the fact everywhere; the answer in thread B still contained it.

The fix enumerates the owner's threads (``SessionService.list_thread_ids``, the same
source ``MemoryClearService`` uses) and purges each pad; this file keeps the audit's
two-thread scenario as a live gate, and ``tests/unit/test_memory_forget_scratchpad_fanout.py``
covers the boundaries (thread scope, failure, cap).
"""

from __future__ import annotations

import pytest

from palatium_ai.application.services.hitl_service import HitlService
from palatium_ai.application.services.memory_forget_service import MemoryForgetService
from palatium_ai.application.services.session_scratchpad import SessionScratchpadService
from palatium_ai.application.services.session_service import SessionService
from palatium_ai.domain.memory.clear_payload import MAX_CLEAR_THREADS
from palatium_ai.domain.memory.namespaces import user_namespace
from palatium_ai.domain.memory.scratchpad import ScratchpadSlot, SessionScratchpad
from palatium_ai.infrastructure.hitl.memory_store import InMemoryHitlCardStore
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort
from tests.conftest import make_platform_mcp_registry

pytestmark = pytest.mark.asyncio()

_USER = "repro-forget-user"
_THREAD_A = "repro-forget-a"
_THREAD_B = "repro-forget-b"
_PIN_TEXT = "deploy port is 5432"


class _UserThreads:
    """``SessionStore`` duck for the fan-out: it only asks which threads the owner has."""

    def __init__(self, thread_ids: tuple[str, ...]) -> None:
        self._thread_ids = thread_ids

    async def list_thread_ids(self, *, user_id: str, limit: int = MAX_CLEAR_THREADS) -> list[str]:
        return list(self._thread_ids)[:limit]


async def test_forget_removes_pins_from_every_thread_of_the_user() -> None:
    port = InMemoryMemoryPort()
    scratchpad = SessionScratchpadService(port)
    await port.put(
        namespace=user_namespace(_USER),
        key="deploy-port",
        value={"text": "Deploy port is 5432", "user_id": _USER, "confidence": 1.0},
    )
    for thread_id in (_THREAD_A, _THREAD_B):
        await scratchpad.save(
            SessionScratchpad(thread_id=thread_id, slots=(ScratchpadSlot(key="pin", text=_PIN_TEXT),)),
            user_id=_USER,
        )

    service = MemoryForgetService(
        hitl_service=HitlService(InMemoryHitlCardStore(), signing_secret="unit-test-hitl-hmac-key-32bytes!!"),
        mcp_registry=make_platform_mcp_registry(memory_port=port),
        memory_port=port,
        scratchpad=scratchpad,
        session_service=SessionService(_UserThreads((_THREAD_A, _THREAD_B))),  # type: ignore[arg-type]
    )
    card = await service.request_forget(
        thread_id=_THREAD_A,
        owner_user_id=_USER,
        org_id="repro-org",
        namespace_kind="user",
        scope_id=_USER,
        entry_key="deploy-port",
    )
    outcome = await service.execute_after_approval(task_id=card.task_id)

    # The requesting thread's pad is purged.
    assert (await scratchpad.load(thread_id=_THREAD_A, user_id=_USER)).slots == ()

    # The audit finding: no other thread of the user keeps answering the fact.
    assert (await scratchpad.load(thread_id=_THREAD_B, user_id=_USER)).slots == ()
    assert outcome["scratchpad_cleared"] == 2
