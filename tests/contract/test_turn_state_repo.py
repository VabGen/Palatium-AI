"""SPEC-002 contract: a turn's state is read once, written once, and never silently clobbered.

``test_i6_*`` pins that the skip branch is gone and that ``TurnState`` exists. This file pins
the behaviour that makes ``TurnState`` worth storing: optimistic concurrency (``expected_version``),
``active_document_id`` surviving a follow-up without a new mention, and requirement accumulation
without duplicates. A green ``TurnState`` constructor with a repo that overwrites blindly would
satisfy the invariant test and lose the first concurrent turn.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from palatium_ai.application.services.turn_state_service import ResolvedTurnDocuments, TurnStateService
from palatium_ai.domain.ports.turn_state import TurnStateVersionConflictError
from palatium_ai.domain.turn.state import Requirement, TurnState

_POLICY_VERSION = "1"

_DOC = UUID("11111111-1111-1111-1111-111111111111")
_OTHER = UUID("22222222-2222-2222-2222-222222222222")


class _MemoryRepo:
    """Minimal ``TurnStateRepo`` fake: the version check is the behaviour under test."""

    def __init__(self) -> None:
        self.rows: dict[str, TurnState] = {}
        self.saves = 0

    async def load(self, thread_id: str) -> TurnState:
        stored = self.rows.get(thread_id)
        if stored is None:
            return TurnState(thread_id=thread_id, policy_version=_POLICY_VERSION)
        return stored

    async def save(self, state: TurnState, *, expected_version: int) -> TurnState:
        stored = self.rows.get(state.thread_id)
        current = stored.version if stored is not None else 0
        if current != expected_version:
            msg = f"version conflict: stored={current} expected={expected_version}"
            raise TurnStateVersionConflictError(msg)
        saved = state.model_copy(update={"version": current + 1})
        self.rows[saved.thread_id] = saved
        self.saves += 1
        return saved


def _service(repo: _MemoryRepo) -> TurnStateService:
    return TurnStateService(repo=repo, policy_version=_POLICY_VERSION)


@pytest.mark.asyncio()
async def test_begin_returns_a_fresh_state_for_an_unknown_thread() -> None:
    repo = _MemoryRepo()
    state = await _service(repo).begin("thread-1", locale="ru-RU")

    assert (state.version, state.policy_version, state.resolved_attachments) == (0, _POLICY_VERSION, ())


@pytest.mark.asyncio()
async def test_commit_writes_once_and_bumps_the_version() -> None:
    repo = _MemoryRepo()
    service = _service(repo)
    state = await service.begin("thread-1")
    saved = await service.commit(state)

    assert repo.saves == 1
    assert saved.version == 1
    assert (await repo.load("thread-1")).version == 1


@pytest.mark.asyncio()
async def test_a_stale_version_is_refused_not_overwritten() -> None:
    repo = _MemoryRepo()
    service = _service(repo)
    first = await service.begin("thread-1")
    stale = await service.begin("thread-1")
    await service.commit(first)

    with pytest.raises(TurnStateVersionConflictError):
        await service.commit(stale)


@pytest.mark.asyncio()
async def test_begin_rebases_a_turn_started_under_an_older_policy() -> None:
    repo = _MemoryRepo()
    repo.rows["thread-1"] = TurnState(thread_id="thread-1", policy_version="0", revisions_count=2)
    state = await _service(repo).begin("thread-1")

    assert (state.policy_version, state.revisions_count) == (_POLICY_VERSION, 0)


def test_resolution_admits_the_active_document_into_the_resolved_set() -> None:
    state = TurnState(thread_id="thread-1", policy_version=_POLICY_VERSION)
    updated = TurnStateService.apply_resolution(state, ResolvedTurnDocuments(active_document_id=_DOC))

    assert updated.active_document_id == _DOC
    assert updated.resolved_attachments == (_DOC,)


def test_a_follow_up_without_a_mention_keeps_the_active_document() -> None:
    state = TurnState(thread_id="thread-1", policy_version=_POLICY_VERSION, active_document_id=_DOC, resolved_attachments=(_DOC,))
    updated = TurnStateService.apply_resolution(state, ResolvedTurnDocuments(resolved=(_DOC,)))

    assert updated.active_document_id == _DOC


def test_a_new_resolution_switches_the_active_document() -> None:
    state = TurnState(thread_id="thread-1", policy_version=_POLICY_VERSION, active_document_id=_DOC, resolved_attachments=(_DOC,))
    updated = TurnStateService.apply_resolution(state, ResolvedTurnDocuments(resolved=(_OTHER,), active_document_id=_OTHER))

    assert updated.active_document_id == _OTHER
    assert updated.resolved_attachments == (_OTHER,)


def test_requirements_accumulate_without_duplicates() -> None:
    turn_id = uuid4()
    state = TurnState(thread_id="thread-1", policy_version=_POLICY_VERSION)
    recs = Requirement(id="recs", text="и рекомендации", source_turn_id=turn_id)
    brief = Requirement(id="brief", text="тезисно", source_turn_id=turn_id)

    updated = TurnStateService.apply_requirements(state, (recs, brief, recs))

    assert [item.id for item in updated.requirements] == ["recs", "brief"]


def test_active_document_must_be_part_of_the_resolved_set() -> None:
    with pytest.raises(ValueError, match="active_document_id"):
        TurnState(
            thread_id="thread-1",
            policy_version=_POLICY_VERSION,
            active_document_id=_DOC,
            resolved_attachments=(_OTHER,),
        )


def test_duplicate_attachment_ids_are_refused() -> None:
    with pytest.raises(ValueError, match="дубликаты"):
        TurnState(thread_id="thread-1", policy_version=_POLICY_VERSION, resolved_attachments=(_DOC, _DOC))


def test_policy_version_is_required() -> None:
    with pytest.raises(ValueError):
        TurnState(thread_id="thread-1")  # type: ignore[call-arg]
