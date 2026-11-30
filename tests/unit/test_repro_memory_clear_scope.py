# tests/unit/test_repro_memory_clear_scope.py

"""What an approved "clear all memory" actually erases — and the bucket it deliberately keeps.

History. The 2026-11-27 audit found that ``MemoryClearService`` delegated a single
``clear_namespace(user_id=<owner>, namespaces=None)``: rows live under three owners
(``<user>``, ``thread:<id>``, ``org:<id>``), so the user row disappeared while the thread
tier and its scratchpad stayed behind — under a card that said "all memory". The file was
a ``xfail(strict=True)`` repro of that defect.

The fix (P1-1 option (a)) landed, so the marker had to go in the same change — and with it
the third assertion, which was never a defect: shared ``org:`` rows are **not** personal
data and are kept on purpose (``memory_clear_service._clear_owned_threads`` docstring,
``MASTER_PLAN.md`` §3.1.3 п.1). Keeping an `xfail` that demands their deletion would pin a
rejected product decision as a bug.

What this file now guards, as a green contract:

* the user-scoped row is erased;
* the thread tier is erased **because a session row names the thread** — the service never
  guesses ownership from the ``thread:`` prefix (``session_service`` is always wired in
  ``bootstrap._build_memory_op_runtime``);
* the scratchpad, which lives in the same thread namespace, goes with it;
* the ``org:`` row survives, and the confirmation does not claim otherwise;
* the outcome reports a complete erase (``threads_truncated=False``), not the capped one.

The remaining erasure gaps of the audit are separate files and still marked:
``test_repro_memory_forget_pins.py`` (a pin outside ``payload.thread_id``),
``test_repro_neo4j_fact_erasure.py`` (graph text survives ``forget``),
``test_repro_scratchpad_ingress.py`` (a credential pin is stored verbatim).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from palatium_ai.application.services.hitl_service import HitlService
from palatium_ai.application.services.memory_clear_service import MemoryClearService
from palatium_ai.application.services.session_scratchpad import SCRATCHPAD_ENTRY_KEY, SessionScratchpadService
from palatium_ai.domain.memory.namespaces import org_namespace, thread_namespace, user_namespace
from palatium_ai.domain.memory.scratchpad import ScratchpadSlot, SessionScratchpad
from palatium_ai.infrastructure.hitl.memory_store import InMemoryHitlCardStore
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort
from palatium_ai.infrastructure.memory.memory_op_queue import InMemoryMemoryOpQueue

pytestmark = pytest.mark.asyncio()

_USER = "repro-clear-user"
_THREAD = "repro-clear-thread"
_ORG = "repro-clear-org"


def _session_service(*thread_ids: str) -> SimpleNamespace:
    """The one method the clear uses: the ownership record, not the namespace string."""

    async def list_thread_ids(*, user_id: str, limit: int) -> list[str]:
        assert user_id == _USER
        return list(thread_ids)[:limit]

    return SimpleNamespace(list_thread_ids=list_thread_ids)


async def _seed(port: InMemoryMemoryPort) -> None:
    await port.put(
        namespace=user_namespace(_USER),
        key="pref",
        value={"text": "User prefers Russian responses.", "user_id": _USER, "confidence": 1.0},
    )
    await port.put(
        namespace=thread_namespace(_THREAD),
        key="thread-fact",
        value={"text": "Fact stated in this thread.", "user_id": _USER, "confidence": 1.0},
    )
    await port.put(
        namespace=org_namespace(_ORG),
        key="org-fact",
        value={"text": "Fact shared with the org.", "user_id": _USER, "confidence": 1.0},
    )
    await SessionScratchpadService(port).save(
        SessionScratchpad(
            thread_id=_THREAD,
            slots=(ScratchpadSlot(key="pin", text="pinned note from this thread"),),
        ),
        user_id=_USER,
    )


def _service(port: InMemoryMemoryPort) -> MemoryClearService:
    return MemoryClearService(
        hitl_service=HitlService(InMemoryHitlCardStore(), signing_secret="unit-test-hitl-hmac-key-32bytes!!"),
        memory_port=port,
        memory_op_queue=InMemoryMemoryOpQueue(),
        # Production always passes one (``bootstrap._build_memory_op_runtime``): without it
        # the thread tier is unreachable by design, not by accident.
        session_service=_session_service(_THREAD),  # type: ignore[arg-type]
    )


async def _run_clear(service: MemoryClearService) -> dict[str, object]:
    card = await service.request_clear(thread_id=_THREAD, owner_user_id=_USER, org_id=_ORG)
    return await service.execute_after_approval(task_id=card.task_id)


async def test_clear_erases_the_user_row_thread_tier_and_scratchpad_but_not_org() -> None:
    """The shipped scope, pinned: personal data goes, shared org data stays."""
    port = InMemoryMemoryPort()
    await _seed(port)

    outcome = await _run_clear(_service(port))

    # Personal: the owner-scoped row and the whole thread namespace (fact + scratchpad).
    assert await port.get(namespace=user_namespace(_USER), key="pref") is None
    assert await port.get(namespace=thread_namespace(_THREAD), key="thread-fact") is None
    assert await port.get(namespace=thread_namespace(_THREAD), key=SCRATCHPAD_ENTRY_KEY) is None

    # Shared: a deliberate product decision, not an oversight — no "clear all" card may
    # erase another reader's org knowledge.
    assert await port.get(namespace=org_namespace(_ORG), key="org-fact") is not None

    # One thread bucket walked, two rows from it, and no cap claim.
    assert outcome["thread_count"] == 1
    assert outcome["thread_rows_deleted"] == 2
    assert outcome["threads_truncated"] is False
    assert outcome["summary_code"] == "off_graph_memory_cleared"


async def test_without_a_session_record_the_thread_tier_is_not_guessed_at() -> None:
    """Ownership comes from ``sessions``; a missing session service narrows the erase.

    ``bootstrap`` always wires one, so this is the degraded shape (a memory port without a
    session store: tests, stubs). The contract is the *absence* of guessing: the service
    does not derive ``thread:<id>`` from the namespace and does not delete what it cannot
    prove is the caller's. Retention reclaims such rows by ``expires_at``.
    """
    port = InMemoryMemoryPort()
    await _seed(port)

    service = MemoryClearService(
        hitl_service=HitlService(InMemoryHitlCardStore(), signing_secret="unit-test-hitl-hmac-key-32bytes!!"),
        memory_port=port,
        memory_op_queue=InMemoryMemoryOpQueue(),
    )
    outcome = await _run_clear(service)

    assert await port.get(namespace=user_namespace(_USER), key="pref") is None
    assert await port.get(namespace=thread_namespace(_THREAD), key="thread-fact") is not None
    assert outcome["threads_truncated"] is False
