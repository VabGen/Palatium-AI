# tests/unit/test_turn_state_session_repo.py

"""``TurnState`` as a typed projection of ``sessions.context`` (SPEC-002 §12 п.1, Wave 9).

The migration contract under test is narrow and deliberate:

* ``turn_state`` is the single authoritative key (one writer, one owner);
* the legacy ``pending_attachment_ids`` key is still *read* (threads written before this wave) and
  still *mirrored* (an existing reader depends on it) — retiring it is one deletion, not a hunt;
* the version check refuses a stale write instead of silently moving ``active_document_id``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from palatium_ai.application.services.turn_state_service import ResolvedTurnDocuments, TurnStateService
from palatium_ai.application.services.turn_state_session_repo import (
    LEGACY_PENDING_ATTACHMENT_IDS_KEY,
    TURN_STATE_CONTEXT_KEY,
    SessionContextTurnStateRepo,
)
from palatium_ai.domain.ports.turn_state import TurnStateVersionConflictError
from palatium_ai.domain.sessions.models import SessionRecord
from palatium_ai.domain.turn.state import Requirement

_POLICY = "policy-2026-11-18"


class _SessionStore:
    """Minimal ``SessionStore`` fake: the context merge is the behaviour under test."""

    def __init__(self) -> None:
        self.rows: dict[str, SessionRecord] = {}
        self.touch_calls: list[dict[str, object]] = []

    async def get_by_thread_id(self, *, thread_id: str) -> SessionRecord | None:
        return self.rows.get(thread_id)

    async def touch_session(
        self,
        *,
        thread_id: str,
        user_id: str | None = None,
        title: str | None = None,
        context_patch: dict[str, object] | None = None,
        status: str = "active",
        expected_turn_state_version: int | None = None,
    ) -> SessionRecord:
        existing = self.rows.get(thread_id)
        context = existing.context if existing is not None else {}
        if expected_turn_state_version is not None:
            stored = context.get(TURN_STATE_CONTEXT_KEY)
            stored_version = stored.get("version", 0) if isinstance(stored, dict) else 0
            if stored_version != expected_turn_state_version:
                msg = f"turn state moved: expected {expected_turn_state_version}, stored {stored_version}"
                raise TurnStateVersionConflictError(msg)
        self.touch_calls.append(dict(context_patch or {}))
        now = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
        row = SessionRecord(
            id=existing.id if existing is not None else uuid4(),
            thread_id=thread_id,
            user_id=existing.user_id if existing is not None else user_id,
            status=status,
            title=title or (existing.title if existing is not None else None),
            context={**(existing.context if existing is not None else {}), **(context_patch or {})},
            created_at=existing.created_at if existing is not None else now,
            updated_at=now,
        )
        self.rows[thread_id] = row
        return row

    def seed_context(self, thread_id: str, context: dict[str, object]) -> None:
        now = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
        self.rows[thread_id] = SessionRecord(
            id=uuid4(),
            thread_id=thread_id,
            status="active",
            context=dict(context),
            created_at=now,
            updated_at=now,
        )


def _repo(store: _SessionStore) -> SessionContextTurnStateRepo:
    return SessionContextTurnStateRepo(sessions=store, policy_version=_POLICY)


@pytest.mark.asyncio()
async def test_unknown_thread_loads_a_fresh_state() -> None:
    state = await _repo(_SessionStore()).load("thread-new")

    assert state.thread_id == "thread-new"
    assert state.version == 0
    assert state.policy_version == _POLICY
    assert state.active_document_id is None


@pytest.mark.asyncio()
async def test_save_is_visible_to_the_next_turn() -> None:
    store = _SessionStore()
    repo = _repo(store)
    doc = uuid4()
    state = (await repo.load("thread-1")).with_active_document(doc)

    saved = await repo.save(state, expected_version=0)
    reloaded = await repo.load("thread-1")

    assert saved.version == 1
    assert reloaded.active_document_id == doc
    assert reloaded.resolved_attachments == (doc,)
    assert reloaded.version == 1


@pytest.mark.asyncio()
async def test_turn_state_is_the_authoritative_key() -> None:
    store = _SessionStore()
    repo = _repo(store)
    doc = uuid4()

    await repo.save((await repo.load("thread-1")).with_active_document(doc), expected_version=0)

    stored = store.rows["thread-1"].context[TURN_STATE_CONTEXT_KEY]
    assert isinstance(stored, dict)
    assert stored["active_document_id"] == str(doc)


@pytest.mark.asyncio()
async def test_legacy_key_is_mirrored_for_the_existing_reader() -> None:
    """The old reader (``IntentService._pending_attachment_ids``) keeps working after a save."""
    store = _SessionStore()
    repo = _repo(store)
    first, second = uuid4(), uuid4()

    await repo.save((await repo.load("thread-1")).with_active_document(first), expected_version=0)
    state = await repo.load("thread-1")
    await repo.save(
        TurnStateService.apply_resolution(state, ResolvedTurnDocuments(resolved=(first, second), active_document_id=second)),
        expected_version=1,
    )

    legacy = store.rows["thread-1"].context[LEGACY_PENDING_ATTACHMENT_IDS_KEY]
    assert legacy == f"{first},{second}"


@pytest.mark.asyncio()
async def test_legacy_single_attachment_projects_to_active_document() -> None:
    """One pending file has no ambiguity: it is the document the thread is working on."""
    store = _SessionStore()
    doc = uuid4()
    store.seed_context("thread-legacy", {LEGACY_PENDING_ATTACHMENT_IDS_KEY: str(doc)})

    state = await _repo(store).load("thread-legacy")

    assert state.resolved_attachments == (doc,)
    assert state.active_document_id == doc
    assert state.version == 0, "a projected legacy state was never versioned by this store"


@pytest.mark.asyncio()
async def test_legacy_multiple_attachments_do_not_guess_the_active_one() -> None:
    """Two candidates ⇒ no stored answer. Guessing here rebuilds the defect I6 exists for."""
    store = _SessionStore()
    first, second = uuid4(), uuid4()
    store.seed_context("thread-legacy", {LEGACY_PENDING_ATTACHMENT_IDS_KEY: f"{first},{second}"})

    state = await _repo(store).load("thread-legacy")

    assert set(state.resolved_attachments) == {first, second}
    assert state.active_document_id is None


@pytest.mark.asyncio()
async def test_legacy_duplicates_are_collapsed() -> None:
    store = _SessionStore()
    doc = uuid4()
    store.seed_context("thread-legacy", {LEGACY_PENDING_ATTACHMENT_IDS_KEY: f"{doc},{doc}"})

    state = await _repo(store).load("thread-legacy")

    assert state.resolved_attachments == (doc,), "duplicates violate TurnState uniqueness on construct"


@pytest.mark.asyncio()
async def test_stale_expected_version_is_refused_and_nothing_is_written() -> None:
    store = _SessionStore()
    repo = _repo(store)
    doc = uuid4()
    await repo.save((await repo.load("thread-1")).with_active_document(doc), expected_version=0)
    writes_before = len(store.touch_calls)

    stale = (await repo.load("thread-1")).model_copy(update={"version": 0})
    with pytest.raises(TurnStateVersionConflictError):
        await repo.save(stale, expected_version=0)

    assert len(store.touch_calls) == writes_before, "a refused write must not reach the store"
    assert (await repo.load("thread-1")).version == 1


@pytest.mark.asyncio()
async def test_the_store_check_catches_a_version_that_moved_after_the_pre_read() -> None:
    """R1: ранний ``load`` не доказательство — версия сверяется в самом хранилище.

    Хранилище отдаёт устаревшую версию при чтении (как если бы второй ход записал между
    ``load`` и ``save``), но внутри записи версия уже другая. Если бы CAS жил только в
    сервисе, эта запись прошла бы и затёрла состояние второго хода.
    """
    store = _SessionStore()
    repo = _repo(store)
    doc = uuid4()
    await repo.save((await repo.load("thread-1")).with_active_document(doc), expected_version=0)

    stale = (await repo.load("thread-1")).model_copy(update={"version": 0})
    writes_before = len(store.touch_calls)

    # Проверка в хранилище, а не в сервисе: вызываем порт напрямую.
    with pytest.raises(TurnStateVersionConflictError):
        await store.touch_session(
            thread_id="thread-1",
            context_patch={TURN_STATE_CONTEXT_KEY: stale.model_dump(mode="json")},
            expected_turn_state_version=0,
        )

    assert len(store.touch_calls) == writes_before
    assert (await repo.load("thread-1")).version == 1


@pytest.mark.asyncio()
async def test_mixing_state_version_and_expected_version_is_a_programming_error() -> None:
    store = _SessionStore()
    repo = _repo(store)
    state = await repo.load("thread-1")

    with pytest.raises(ValueError, match="expected_version"):
        await repo.save(state.model_copy(update={"version": 3}), expected_version=0)


@pytest.mark.asyncio()
async def test_corrupt_payload_falls_back_to_a_fresh_state() -> None:
    """Garbage must not brick the thread: fall back to "we do not know the file", log, continue."""
    store = _SessionStore()
    store.seed_context("thread-1", {TURN_STATE_CONTEXT_KEY: {"active_document_id": "not-a-uuid"}})

    state = await _repo(store).load("thread-1")

    assert state.version == 0
    assert state.active_document_id is None


@pytest.mark.asyncio()
async def test_policy_version_mismatch_is_left_to_the_service() -> None:
    """The repo stores what it is given; the turn's policy reset is the service's rule."""
    store = _SessionStore()
    repo = _repo(store)
    old = (await repo.load("thread-1")).model_copy(update={"policy_version": "policy-old"})
    await repo.save(old, expected_version=0)

    service = TurnStateService(repo=repo, policy_version=_POLICY)
    begun = await service.begin("thread-1")

    assert begun.policy_version == _POLICY


@pytest.mark.asyncio()
async def test_requirements_survive_the_roundtrip() -> None:
    store = _SessionStore()
    repo = _repo(store)
    turn_id = uuid4()
    recs = Requirement(id="recs", text="и рекомендации", source_turn_id=turn_id)
    state = TurnStateService.apply_requirements(await repo.load("thread-1"), (recs,))

    await repo.save(state, expected_version=0)
    reloaded = await repo.load("thread-1")

    assert [item.id for item in reloaded.requirements] == ["recs"]
    assert reloaded.requirements[0].source_turn_id == UUID(str(turn_id))


@pytest.mark.asyncio()
async def test_service_commit_writes_once_and_reports_the_new_version() -> None:
    store = _SessionStore()
    repo = _repo(store)
    service = TurnStateService(repo=repo, policy_version=_POLICY)
    doc = uuid4()

    begun = await service.begin("thread-1")
    resolved = TurnStateService.apply_resolution(begun, ResolvedTurnDocuments(active_document_id=doc))
    committed = await service.commit(resolved)

    assert committed.version == 1
    assert committed.active_document_id == doc
    assert len(store.touch_calls) == 1, "one write per turn is the contract"
