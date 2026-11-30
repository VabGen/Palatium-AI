"""P1-1 (option a): an approved Clear Memories erases every *personal* tier.

The product decision (owner's answer, 2026-11-27):

* Clear deletes the human's ``user/<id>`` rows, every ``chat/thread/<id>`` row of a
  thread the ``sessions`` table attributes to that human, and the thread scratchpad
  that lives in the same thread namespace.
* Clear does **not** delete shared ``org/<org>`` rows: they are not personal data, and
  the UI sentence says "your memory". Org retention is a separate, platform decision.
* A residual ``thread:<id>`` bucket with no ``sessions`` row is **not** guessed at and
  survives this clear. It is not a leak: it is unreachable by any owner-scoped read,
  and the platform retention job (``MemoryRetentionHandler``, SECURITY DEFINER RPC
  without a user filter) deletes it by ``expires_at``.

Option (b) — a dedicated human owner column on ``memory.entries`` so the clear does not
need the session list at all — is recorded in ``docs/hardening/MASTER_PLAN.md`` as the
next step; it needs a migration and is deliberately out of this change.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from palatium_ai.application.services.memory_clear_service import MemoryClearService
from palatium_ai.application.services.session_scratchpad import (
    SCRATCHPAD_ENTRY_KEY,
    SessionScratchpadService,
)
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.hitl.cards import HITLCardView, default_tool_approval_options
from palatium_ai.domain.memory.clear_payload import MAX_CLEAR_THREADS
from palatium_ai.domain.memory.namespaces import (
    org_namespace,
    thread_namespace,
    thread_owner_id,
    user_namespace,
)
from palatium_ai.domain.memory.scratchpad import ScratchpadSlot, SessionScratchpad
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort
from palatium_ai.infrastructure.memory.user_scope import resolve_user_id

USER_ID = "user-1"
ORG_ID = "org-1"
OWNED_THREAD = "thread-owned"
ARCHIVED_THREAD = "thread-archived"
ORPHAN_THREAD = "thread-no-session-row"

PAD_SLOT = ScratchpadSlot(key="pin-port", text="порт 5433", kind="fact", confidence=1.0)


def _card(*, task_id: str) -> HITLCardView:
    return HITLCardView(
        card_id="hitl-clear",
        thread_id=OWNED_THREAD,
        task_id=task_id,
        purpose="mcp_tool_approval",
        title="Approve MCP tool: platform.clear_memory",
        body="clear",
        options=default_tool_approval_options(),
        risk_score=0.9,
        created_at=datetime.now(UTC),
        expires_at=datetime.now(UTC),
        owner_user_id=USER_ID,
        org_id=ORG_ID,
    )


async def _seed(port: InMemoryMemoryPort, thread_id: str) -> None:
    await port.put(
        namespace=thread_namespace(thread_id),
        key=f"note-{thread_id}",
        value={"text": "факт треда", "kind": "fact", "confidence": 1.0},
    )


def _service(port: InMemoryMemoryPort, thread_ids: list[str] | None) -> MemoryClearService:
    hitl = SimpleNamespace(create_tool_approval_card=AsyncMock(side_effect=lambda **kwargs: _card(task_id=kwargs["task_id"])))
    ops = SimpleNamespace(enqueue=AsyncMock(return_value="enqueued"))
    sessions = None if thread_ids is None else SimpleNamespace(list_thread_ids=AsyncMock(return_value=thread_ids))
    return MemoryClearService(
        hitl_service=hitl,
        memory_port=port,
        memory_op_queue=ops,
        session_service=sessions,
    )


async def _run_clear(service: MemoryClearService) -> dict[str, object]:
    card = await service.request_clear(thread_id=OWNED_THREAD, owner_user_id=USER_ID, org_id=ORG_ID)
    return await service.execute_after_approval(task_id=card.task_id)


@pytest.mark.asyncio()
async def test_clear_erases_user_thread_and_scratchpad_but_keeps_org() -> None:
    port = InMemoryMemoryPort()
    await port.put(
        namespace=user_namespace(USER_ID),
        key="pref-lang",
        value={"text": "предпочитает русский", "kind": "preference", "confidence": 1.0},
    )
    await _seed(port, OWNED_THREAD)
    await _seed(port, ARCHIVED_THREAD)
    await _seed(port, ORPHAN_THREAD)
    await port.put(
        namespace=org_namespace(ORG_ID),
        key="org-note",
        value={"text": "регламент", "kind": "fact", "confidence": 1.0},
    )
    await SessionScratchpadService(port).save(
        SessionScratchpad(thread_id=OWNED_THREAD, slots=(PAD_SLOT,)),
        user_id=USER_ID,
    )

    # The archived thread is still owned by the human: the session list must include it,
    # which is why the repository query deliberately does not filter on ``status``.
    outcome = await _run_clear(_service(port, [OWNED_THREAD, ARCHIVED_THREAD]))

    assert await port.get(namespace=user_namespace(USER_ID), key="pref-lang") is None
    assert await port.get(namespace=thread_namespace(OWNED_THREAD), key=f"note-{OWNED_THREAD}") is None
    assert await port.get(namespace=thread_namespace(OWNED_THREAD), key=SCRATCHPAD_ENTRY_KEY) is None
    assert await port.get(namespace=thread_namespace(ARCHIVED_THREAD), key=f"note-{ARCHIVED_THREAD}") is None
    # Shared org data is not "my memory"; deleting it would erase other people's notes.
    assert await port.get(namespace=org_namespace(ORG_ID), key="org-note") is not None
    assert outcome["thread_rows_deleted"] == 3
    assert outcome["thread_count"] == 2
    # Two owned threads is nowhere near the page cap: nothing was cut, and the sentence
    # stays the ordinary "your memory is cleared".
    assert outcome["threads_truncated"] is False
    assert outcome["summary_code"] == "off_graph_memory_cleared"


@pytest.mark.asyncio()
async def test_residual_thread_without_session_row_survives_and_stays_reachable_by_owner() -> None:
    """No session row ⇒ no ownership proof ⇒ do not delete; retention owns the bucket.

    The row is not readable by any owner-scoped reader (its owner is ``thread:<id>``),
    and the platform retention job removes it by ``expires_at``. The second half of the
    test pins the escape hatch: an explicit cleanup with the *thread* owner can still
    delete it, so the surviving row is addressable, not orphaned forever.
    """
    port = InMemoryMemoryPort()
    await _seed(port, ORPHAN_THREAD)

    await _run_clear(_service(port, []))  # the user's clear sees no threads

    assert await port.get(namespace=thread_namespace(ORPHAN_THREAD), key=f"note-{ORPHAN_THREAD}") is not None

    deleted = await port.clear_namespace(
        user_id=thread_owner_id(ORPHAN_THREAD),
        namespaces=(thread_namespace(ORPHAN_THREAD),),
    )
    assert deleted == 1


@pytest.mark.asyncio()
async def test_clear_without_session_service_reports_zero_instead_of_claiming_success() -> None:
    """A seam without sessions must not pretend the thread tier was cleared."""
    port = InMemoryMemoryPort()
    await _seed(port, OWNED_THREAD)

    outcome = await _run_clear(_service(port, None))

    assert outcome["thread_rows_deleted"] == 0
    assert outcome["thread_count"] == 0
    # No thread list at all is not truncation: zero buckets is an honest, complete zero.
    assert outcome["threads_truncated"] is False
    assert await port.get(namespace=thread_namespace(OWNED_THREAD), key=f"note-{OWNED_THREAD}") is not None


def test_thread_owner_matches_the_write_path() -> None:
    """Clear scopes RLS to the same owner string the writer stamped on the row."""
    assert resolve_user_id(thread_namespace(OWNED_THREAD)) == thread_owner_id(OWNED_THREAD)


@pytest.mark.asyncio()
async def test_clear_at_the_thread_cap_reports_truncation_instead_of_silence() -> None:
    """A user above ``MAX_CLEAR_THREADS`` must hear that only the first page was erased.

    The thread list is capped so one approval cannot become an unbounded scan. At exactly
    the cap the two cases ("owns 5000" / "owns more") are indistinguishable from one page,
    so the clear reports the stronger claim — the limit was reached — in the outcome, the
    audit metadata and the cap metric. Silence here would be a partial erase presented as a
    complete one: the card says "your memory", the user assumes all of it is gone.
    """
    port = InMemoryMemoryPort()
    await _seed(port, OWNED_THREAD)
    await _seed(port, "thread-overflow")
    page = [OWNED_THREAD] + [f"thread-fill-{index}" for index in range(MAX_CLEAR_THREADS - 1)]
    owned = [*page, "thread-overflow"]

    hitl = SimpleNamespace(
        create_tool_approval_card=AsyncMock(side_effect=lambda **kwargs: _card(task_id=kwargs["task_id"])),
    )
    ops = SimpleNamespace(enqueue=AsyncMock(return_value="enqueued"))
    # Faithful seam: the store honours the requested page size, exactly like the repository
    # clamp. A fake that ignored ``limit`` would make the test prove nothing about truncation.
    sessions = SimpleNamespace(
        list_thread_ids=AsyncMock(side_effect=lambda *, user_id, limit: owned[:limit]),
    )
    service = MemoryClearService(
        hitl_service=hitl,
        memory_port=port,
        memory_op_queue=ops,
        session_service=sessions,
    )

    caps_before = agent_metrics.memory_clear_thread_cap_count()
    outcome = await _run_clear(service)

    assert outcome["threads_truncated"] is True
    assert outcome["thread_count"] == MAX_CLEAR_THREADS
    assert outcome["summary_code"] == "off_memory_cleared_partial"
    # The bucket that did not fit is untouched: the test pins "page erased, rest intact",
    # not "everything gone".
    assert await port.get(namespace=thread_namespace("thread-overflow"), key="note-thread-overflow") is not None
    assert agent_metrics.memory_clear_thread_cap_count() == caps_before + 1
    assert agent_metrics.memory_clear_threads() == MAX_CLEAR_THREADS


class _RecordingResult:
    def scalars(self) -> _RecordingResult:
        return self

    def all(self) -> list[str]:
        return []


class _RecordingSession:
    def __init__(self) -> None:
        self.statements: list[str] = []

    async def execute(self, statement: object) -> _RecordingResult:
        self.statements.append(str(statement))
        return _RecordingResult()

    async def __aenter__(self) -> _RecordingSession:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None


@pytest.mark.asyncio()
async def test_repository_thread_ids_include_archived_rows() -> None:
    """``status != 'archived'`` would silently skip memories of archived threads."""
    from palatium_ai.infrastructure.database.repositories import SessionRepository

    session = _RecordingSession()
    repository = SessionRepository(lambda: session)  # type: ignore[arg-type]

    assert await repository.list_thread_ids(user_id=USER_ID) == []
    sql = session.statements[0].lower()
    assert "sessions.user_id" in sql
    assert "status" not in sql
