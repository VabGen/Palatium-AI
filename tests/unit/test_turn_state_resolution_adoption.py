# tests/unit/test_turn_state_resolution_adoption.py

"""Резолвер → `TurnState`: одно отображение, никаких догадок (SPEC-002 §5, §7).

Отображение проверяется отдельно от живого хода, потому что это единственное место, где
исход детерминированного резолвера превращается в «с каким файлом идёт ход». Ошибка здесь
не падает: она тихо привязывает ответ к чужому файлу (055) либо теряет файл, который
пользователь уже назвал (I6). Оба случая — строки ниже.
"""

from __future__ import annotations

from uuid import UUID, uuid4

from palatium_ai.application.services.turn_state_service import (
    ResolvedTurnDocuments,
    TurnStateService,
    resolution_to_documents,
)
from palatium_ai.domain.policies.file_reference import FileReferenceResolution
from palatium_ai.domain.turn.state import TurnState

_POLICY = "v-test"


def _state(*ids: UUID, active: UUID | None = None) -> TurnState:
    return TurnState(
        thread_id="thread-1",
        policy_version=_POLICY,
        resolved_attachments=tuple(ids),
        active_document_id=active,
    )


def _named(doc: UUID, filename: str = "заявка.docx") -> FileReferenceResolution:
    return FileReferenceResolution(
        status="resolved",
        attachment_id=doc,
        attachment_ids=(doc,),
        filename=filename,
        candidates=(filename,),
        reason="name_in_turn_text",
    )


def test_single_explicit_upload_becomes_the_active_document() -> None:
    doc = uuid4()

    documents = resolution_to_documents(None, explicit_ids=(doc,))

    assert documents.resolved == (doc,)
    assert documents.active_document_id == doc


def test_two_explicit_uploads_do_not_pick_an_active_document() -> None:
    """Two files and no mention is the user's choice, not the code's (055)."""
    first, second = uuid4(), uuid4()

    documents = resolution_to_documents(None, explicit_ids=(first, second))

    assert documents.resolved == (first, second)
    assert documents.active_document_id is None


def test_named_resolution_selects_among_several_explicit_uploads() -> None:
    first, second = uuid4(), uuid4()

    documents = resolution_to_documents(
        _named(second),
        explicit_ids=(first, second),
        previous=_state(first, second),
    )

    assert documents.resolved == (first, second)
    assert documents.active_document_id == second


def test_single_thread_file_is_not_evidence_for_an_unrelated_ask() -> None:
    """``single_thread_file`` is a policy convenience, not a named reference (055)."""
    stored, other = uuid4(), uuid4()
    convenience = FileReferenceResolution(
        status="resolved",
        attachment_id=stored,
        attachment_ids=(stored,),
        filename="старый.docx",
        candidates=("старый.docx",),
        reason="single_thread_file",
    )

    documents = resolution_to_documents(
        convenience,
        previous=_state(other, active=other),
    )

    # The ask named nothing: the turn keeps the document the thread was already using,
    # and never adopts "the only file in the registry" just because it exists.
    assert documents.active_document_id == other


def test_ambiguous_subset_does_not_choose_for_the_user() -> None:
    first, second, prior = uuid4(), uuid4(), uuid4()
    ambiguous = FileReferenceResolution(
        status="ambiguous",
        candidates=("Скан 1.pdf", "Скан 2.pdf"),
        reason="several_names_in_turn_text",
    )

    documents = resolution_to_documents(
        ambiguous,
        previous=_state(first, second, prior, active=prior),
    )

    assert documents.resolved == (first, second, prior)
    assert documents.active_document_id == prior


def test_named_miss_keeps_the_previous_document_and_adds_nothing() -> None:
    prior = uuid4()
    missing = FileReferenceResolution(
        status="no_match",
        requested_name="missing-report.pdf",
        candidates=("старый.docx",),
        reason="names_foreign_document",
    )

    documents = resolution_to_documents(missing, previous=_state(prior, active=prior))

    assert documents.resolved == (prior,)
    assert documents.active_document_id == prior


def test_all_files_ask_resolves_the_whole_set() -> None:
    first, second = uuid4(), uuid4()
    all_requested = FileReferenceResolution(
        status="resolved",
        attachment_id=first,
        attachment_ids=(first, second),
        reason="all_requested",
    )

    documents = resolution_to_documents(all_requested)

    assert documents.resolved == (first, second)
    assert documents.active_document_id == first


def test_empty_turn_without_a_previous_state_stays_empty() -> None:
    documents = resolution_to_documents(None)

    assert documents == ResolvedTurnDocuments()


def test_apply_resolution_keeps_the_active_document_inside_the_resolved_set() -> None:
    """The composition with ``TurnStateService`` must not build an invalid ``TurnState``."""
    prior, fresh = uuid4(), uuid4()
    state = _state(prior, active=prior)

    updated = TurnStateService.apply_resolution(
        state,
        resolution_to_documents(None, explicit_ids=(fresh,), previous=state),
    )

    assert updated.resolved_attachments == (fresh,)
    assert updated.active_document_id == fresh
