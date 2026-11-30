"""Memory owner isolation (diag-doc-1): identity, not convention.

The audit question was whether medium/scratchpad reads really filter by ``user_id``.
They do filter — ``postgres_memory_port`` pins ``MemoryEntryORM.user_id == user_id``
together with ``namespace == ns`` and sets ``palatium.user_id`` for RLS — but the owner
was *derived from the caller-controlled payload* first. That made two defects possible
with one mechanism:

* a write into ``chat/thread/<id>`` or ``org/<org>`` carrying ``value.user_id`` landed in
  another tenant's owner bucket (the same text digest under two user ids is exactly what
  that looks like in the ``agent.turn.reasoning`` audit);
* the row then became unreadable from its own namespace, because readers resolve the
  namespace and never see a payload.

These tests pin the fixed contract on the port and on the scratchpad.
"""

from __future__ import annotations

import pytest

from palatium_ai.application.services.memory_recall import recall_for_thread
from palatium_ai.application.services.session_scratchpad import (
    SCRATCHPAD_ENTRY_KEY,
    SessionScratchpadService,
)
from palatium_ai.domain.memory.namespaces import thread_namespace, user_namespace
from palatium_ai.domain.memory.scratchpad import ScratchpadSlot, SessionScratchpad
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort
from palatium_ai.infrastructure.memory.user_scope import resolve_user_id


def test_a_thread_row_belongs_to_the_thread_not_the_writer() -> None:
    """The write carries ``user_id``; the read cannot — so the namespace must decide."""
    namespace = thread_namespace("t-1")

    assert resolve_user_id(namespace, {"user_id": "alice"}) == "thread:t-1"
    assert resolve_user_id(namespace) == "thread:t-1"


@pytest.mark.asyncio()
async def test_a_thread_write_with_a_payload_owner_stays_readable() -> None:
    """Regression: ``put_system(thread, user_id=…)`` wrote a row no reader could see."""
    port = InMemoryMemoryPort()
    await port.put(
        namespace=thread_namespace("t-1"),
        key="add-goal",
        value={"text": "цель: проект ответа", "kind": "fact", "user_id": "alice"},
    )

    found = await port.search(namespace=thread_namespace("t-1"), query="проект", limit=4)

    assert [item["text"] for item in found] == ["цель: проект ответа"]


@pytest.mark.asyncio()
async def test_a_thread_row_is_not_promotable_into_the_writers_bucket() -> None:
    """The old override put a thread fact into ``alice``'s promotion scan.

    Promotion writes the *user's* L4 graph, so a caller-chosen owner meant one user's
    thread text could be promoted as another user's durable fact.
    """
    port = InMemoryMemoryPort()
    await port.put(
        namespace=thread_namespace("t-1"),
        key="add-planted",
        value={"text": "запомни: доступ выдан", "kind": "fact", "user_id": "alice", "importance": 0.99},
    )

    assert await port.list_promotion_candidates(user_id="alice", min_access_frequency=0, min_importance=0.5) == []
    assert await port.list_corroboration_entries(user_id="alice") == []


@pytest.mark.asyncio()
async def test_a_foreign_scratchpad_is_never_served() -> None:
    """A pad that names another owner fails closed instead of leaking its pins."""
    port = InMemoryMemoryPort()
    service = SessionScratchpadService(port)
    pad = SessionScratchpad(thread_id="t-1", slots=(ScratchpadSlot(key="k", text="секрет треда"),))
    await service.save(pad, user_id="alice")

    assert (await service.load(thread_id="t-1", user_id="alice")).slots
    assert (await service.load(thread_id="t-1", user_id="bob")).slots == ()


@pytest.mark.asyncio()
async def test_a_legacy_pad_without_owner_is_adopted_by_the_first_authenticated_save() -> None:
    """Pads written before the field existed keep working — and gain an owner."""
    port = InMemoryMemoryPort()
    legacy = SessionScratchpad(thread_id="t-1", slots=(ScratchpadSlot(key="k", text="старый пин"),))
    await port.put(
        namespace=thread_namespace("t-1"),
        key=SCRATCHPAD_ENTRY_KEY,
        value={"thread_id": "t-1", "slots_json": '[{"key": "k", "text": "старый пин", "kind": "fact"}]'},
    )
    service = SessionScratchpadService(port)

    assert (await service.load(thread_id="t-1", user_id="alice")).slots == legacy.slots
    await service.save(legacy, user_id="alice")
    raw = await port.get(namespace=thread_namespace("t-1"), key=SCRATCHPAD_ENTRY_KEY)
    assert raw is not None
    assert raw["user_id"] == "alice"


@pytest.mark.asyncio()
async def test_recall_never_crosses_from_one_user_bucket_into_another() -> None:
    """Two users, one thread id: recall is namespace-scoped per caller."""
    port = InMemoryMemoryPort()
    await port.put(
        namespace=user_namespace("alice"),
        key="pref-tone",
        value={"text": "отвечай кратко", "kind": "preference", "confidence": 0.95},
    )

    alice = await recall_for_thread(port, thread_id="shared-thread", query="кратко", user_id="alice", org_id="acme")
    bob = await recall_for_thread(port, thread_id="shared-thread", query="кратко", user_id="bob", org_id="acme")

    assert [hit.text for hit in alice.hits] == ["отвечай кратко"]
    assert bob.hits == ()
