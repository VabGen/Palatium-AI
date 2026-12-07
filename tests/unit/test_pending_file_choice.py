"""Free-text answer to an open file-choice card (B2, 020, 055, 070)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from palatium_ai.application.services.attachment_reference_resolver import AttachmentReferenceResolver
from palatium_ai.domain.attachments.content import AttachmentContent, AttachmentScanSummary
from palatium_ai.domain.hitl.cards import HITLOption
from palatium_ai.domain.hitl.file_choice import (
    ALL_FILES_ACTION_ID,
    FileChoiceCardPolicy,
    PendingFileChoice,
)
from palatium_ai.domain.policies.file_reference import FileRefCandidate
from palatium_ai.domain.policies.pending_file_choice import (
    PendingFileChoiceExpiryPolicy,
    PendingFileChoicePolicy,
)

_ID_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
_ID_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
_ID_C = UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc")
_NAMES = ("ht_1-5.webp", "иван-чай_розница.png", "Заявление.docx")
_NOW = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)


def _files(*names: str) -> tuple[FileRefCandidate, ...]:
    ids = (_ID_A, _ID_B, _ID_C)
    return tuple(FileRefCandidate(attachment_id=ids[index], filename=name, created_at=_NOW) for index, name in enumerate(names))


# --------------------------------------------------------------------------- card → pending


def test_pending_choice_is_read_from_the_rendered_card_order() -> None:
    """The question the next turn answers is the button list, in the order shown."""
    actions = FileChoiceCardPolicy.build_actions(_NAMES, include_all=True)

    pending = FileChoiceCardPolicy.pending_from_actions(actions)

    assert pending is not None
    assert pending.names == _NAMES
    assert ALL_FILES_ACTION_ID not in {*pending.names}, "«все файлы» is not a file position"


def test_a_single_option_is_not_a_question() -> None:
    assert FileChoiceCardPolicy.pending_from_actions(FileChoiceCardPolicy.build_actions(("один.pdf",))) is None


def test_review_card_actions_are_not_a_file_question() -> None:
    """Approve/reject card ids are not ``filesel_*`` — no pending question is left."""
    options = (
        HITLOption(action_id="approve", label="Подтвердить", kind="approve", action_token="tok"),
        HITLOption(action_id="revise", label="Переработать", kind="reject", action_token="tok"),
    )

    assert FileChoiceCardPolicy.pending_from_actions(options) is None


def test_pending_choice_forbids_duplicates_and_empties() -> None:
    with pytest.raises(ValueError):
        PendingFileChoice(names=("a.pdf", "A.PDF"))
    with pytest.raises(ValueError):
        PendingFileChoice(names=("a.pdf", "  "))


def test_pending_choice_ordering_follows_ordinals_not_input_order() -> None:
    """The card writer builds ids in order; a shuffled input must not renumber buttons."""
    shuffled = (
        HITLOption(action_id="filesel_2", label=_NAMES[1], kind="custom", action_token="tok"),
        HITLOption(action_id="filesel_1", label=_NAMES[0], kind="custom", action_token="tok"),
    )

    pending = FileChoiceCardPolicy.pending_from_actions(shuffled)

    assert pending is not None
    assert pending.names == _NAMES[:2]


# --------------------------------------------------------------------------- ordinal answers


@pytest.mark.parametrize(
    "text,expected",
    (
        ("второй", 1),
        ("второй файл", 1),
        ("перечитай второй файл", 1),
        ("2", 1),
        ("выбери 2 файл", 1),
        ("последний", 2),
        ("первый, пожалуйста", 0),
        ("the second file", 1),
    ),
)
def test_an_ordinal_answer_names_a_position(text: str, expected: int) -> None:
    assert PendingFileChoicePolicy.position(text, count=3) == expected


@pytest.mark.parametrize(
    "text",
    (
        "за 3 минуты",
        "второй раз объясни правило",
        "девятый",
        "первый и второй",
        "оба",
        "оба файла",
        "",
        "   ",
    ),
)
def test_a_position_in_a_sentence_is_not_a_pick(text: str) -> None:
    """Fail-closed: an ordinal only counts when every other word is filler."""
    assert PendingFileChoicePolicy.position(text, count=3) is None


# --------------------------------------------------------------------------- picking


def test_a_named_file_is_picked_from_the_card_subset() -> None:
    choice = PendingFileChoice(names=_NAMES[:2])

    pick = PendingFileChoicePolicy.select(choice, _files(*_NAMES[:2]), user_text="дай ht_1-5")

    assert pick is not None
    assert pick.candidate.filename == _NAMES[0]
    assert pick.reason == "pending_choice_name"


def test_an_ordinal_picks_the_button_the_user_saw() -> None:
    choice = PendingFileChoice(names=_NAMES[:2])

    pick = PendingFileChoicePolicy.select(choice, _files(*_NAMES[:2]), user_text="второй файл")

    assert pick is not None
    assert pick.candidate.filename == _NAMES[1]
    assert pick.reason == "pending_choice_ordinal"


def test_a_topical_answer_picks_by_the_file_body() -> None:
    """«файл про иван чай» when both candidates had OCR hits — order decides nothing."""
    candidates = (
        FileRefCandidate(attachment_id=_ID_A, filename=_NAMES[0], search_text="Цена на иван-чай выросла", created_at=_NOW),
        FileRefCandidate(attachment_id=_ID_B, filename=_NAMES[1], search_text="Заявление о повышении оклада", created_at=_NOW),
    )
    choice = PendingFileChoice(names=_NAMES[:2])

    pick = PendingFileChoicePolicy.select(choice, candidates, user_text="файл про иван чай один")

    assert pick is not None
    assert pick.candidate.filename == _NAMES[0]
    assert pick.reason == "pending_choice_content"


def test_words_that_name_nothing_leave_the_question_unanswered() -> None:
    choice = PendingFileChoice(names=_NAMES[:2])

    assert PendingFileChoicePolicy.select(choice, _files(*_NAMES[:2]), user_text="спасибо") is None


def test_a_narrowed_set_is_never_a_pick() -> None:
    """One surviving row is not evidence the user chose it (020)."""
    choice = PendingFileChoice(names=_NAMES[:2])

    assert PendingFileChoicePolicy.select(choice, _files(_NAMES[0]), user_text="первый") is None


# --------------------------------------------------------------------------- resolver


def _rows(names: Sequence[str]) -> list[Any]:
    ids = (_ID_A, _ID_B, _ID_C)
    return [
        SimpleNamespace(
            id=ids[index],
            filename=name,
            status="ready",
            created_at=_NOW,
            derived_text_key=f"derived/{ids[index]}",
        )
        for index, name in enumerate(names)
    ]


def _repository(names: Sequence[str]) -> AsyncMock:
    repository = AsyncMock()
    repository.list_for_thread.return_value = _rows(names)
    return repository


@pytest.mark.asyncio()
async def test_resolver_binds_the_ordinal_answer_to_a_real_row() -> None:
    resolver = AttachmentReferenceResolver(repository=_repository(_NAMES[:2]))
    choice = PendingFileChoice(names=_NAMES[:2])

    resolution = await resolver.resolve_choice_answer(
        user_id="user-1",
        thread_id="thread-1",
        choice=choice,
        user_text="второй",
    )

    assert resolution is not None
    assert resolution.status == "resolved"
    assert resolution.attachment_id == _ID_B
    assert resolution.reason == "pending_choice_ordinal"


@pytest.mark.asyncio()
async def test_resolver_expires_when_a_card_option_is_gone() -> None:
    """The card offered two files; the registry holds one: nothing is guessed."""
    resolver = AttachmentReferenceResolver(repository=_repository(_NAMES[:1]))
    choice = PendingFileChoice(names=_NAMES[:2])

    resolution = await resolver.resolve_choice_answer(
        user_id="user-1",
        thread_id="thread-1",
        choice=choice,
        user_text="первый",
    )

    assert resolution is None


@pytest.mark.asyncio()
async def test_resolver_reads_the_body_only_when_the_words_describe_the_file() -> None:
    """A topical answer needs the OCR preview; a name/ordinal answer must not read blobs."""
    repository = _repository(_NAMES[:2])
    blob = AsyncMock()
    bodies = {
        "derived/" + str(_ID_A): "Цена на иван-чай выросла до 5000 рублей",
        "derived/" + str(_ID_B): "Заявление о повышении оклада",
    }

    def _read(key: str) -> bytes:
        return AttachmentContent(scan=AttachmentScanSummary(action="allow"), safe_text=bodies[key]).model_dump_json().encode()

    blob.read_bytes.side_effect = _read
    resolver = AttachmentReferenceResolver(repository=repository, blob_store=blob)
    choice = PendingFileChoice(names=_NAMES[:2])

    picked = await resolver.resolve_choice_answer(
        user_id="user-1",
        thread_id="thread-1",
        choice=choice,
        user_text="файл про иван чай",
    )
    named = await resolver.resolve_choice_answer(
        user_id="user-1",
        thread_id="thread-1",
        choice=choice,
        user_text="первый",
    )

    assert picked is not None
    assert picked.reason == "pending_choice_content"
    assert picked.attachment_id == _ID_A
    assert named is not None
    assert named.reason == "pending_choice_ordinal"
    assert blob.read_bytes.await_count == 2, "two candidates read once for the topical answer; none for the ordinal"


# --------------------------------------------------------------------------- expiry (sprint A)


def test_expiry_dismisses_unrelated_new_topic() -> None:
    choice = PendingFileChoice(names=_NAMES[:2])
    assert PendingFileChoiceExpiryPolicy.decide("Напиши функцию на Python для факториала", choice) == "dismiss_notice"


def test_expiry_reoffers_when_ask_still_about_files() -> None:
    choice = PendingFileChoice(names=_NAMES[:2])
    assert PendingFileChoiceExpiryPolicy.decide("сравни файлы ещё раз", choice) == "reoffer"
    assert PendingFileChoiceExpiryPolicy.decide(f"разбери {_NAMES[0]}", choice) == "reoffer"


def test_expiry_defers_phatic_without_dismiss_or_reoffer() -> None:
    """Alive: «привет»/«спасибо» must not cancel or remint the open file card."""
    choice = PendingFileChoice(names=_NAMES[:2])
    assert PendingFileChoiceExpiryPolicy.decide("привет", choice) == "defer"
    assert PendingFileChoiceExpiryPolicy.decide("спасибо", choice) == "defer"


def test_expiry_contentful_ask_is_not_defer() -> None:
    """Negative: content after phatic leaves the closed class — not defer."""
    from palatium_ai.domain.policies.extract_admission import ExtractAdmissionPolicy

    choice = PendingFileChoice(names=_NAMES[:2])
    for ask in (
        "привет, а что в файле?",
        "спасибо, а теперь таблицей",
        "hi, what's in the file?",
        "привіт, що у файлі",
        "ку, покажи договор",
        "привёт а что в файле",
        "thanks, now as a table",
    ):
        assert ExtractAdmissionPolicy.is_phatic_only(ask) is False, ask
        assert PendingFileChoiceExpiryPolicy.decide(ask, choice) != "defer", ask


def test_expiry_reoffers_explicit_continue_ask() -> None:
    """Alive: «продолжай» keeps the open file question (vicious cycle fix)."""
    choice = PendingFileChoice(names=_NAMES[:2])
    assert PendingFileChoiceExpiryPolicy.decide("продолжай", choice) == "reoffer"
    assert PendingFileChoiceExpiryPolicy.still_engaged("продолжай", choice) is True


def test_expiry_exhausted_after_max_consecutive_reoffers() -> None:
    """Alive: three unanswered remints → exhausted (explicit notice), not endless reoffer."""
    from palatium_ai.domain.policies.pending_file_choice import MAX_CONSECUTIVE_REOFFERS

    choice = PendingFileChoice(names=_NAMES[:2])
    assert MAX_CONSECUTIVE_REOFFERS == 3
    assert PendingFileChoiceExpiryPolicy.decide("продолжай", choice, reoffer_count=MAX_CONSECUTIVE_REOFFERS - 1) == "reoffer"
    assert PendingFileChoiceExpiryPolicy.decide("продолжай", choice, reoffer_count=MAX_CONSECUTIVE_REOFFERS) == "exhausted"


def test_expiry_defer_expired_after_ttl() -> None:
    """Alive: deferred hold past TTL → defer_expired (notice), not silent drop."""
    from palatium_ai.domain.policies.pending_file_choice import DEFER_TTL_SECONDS

    choice = PendingFileChoice(names=_NAMES[:2])
    assert PendingFileChoiceExpiryPolicy.decide("привет", choice, hold_age_seconds=DEFER_TTL_SECONDS - 1) == "defer"
    assert PendingFileChoiceExpiryPolicy.decide("привет", choice, hold_age_seconds=float(DEFER_TTL_SECONDS)) == "defer_expired"


def test_expiry_still_engaged_on_stem_without_extension() -> None:
    choice = PendingFileChoice(names=("Договор_поставки.pdf", "Смета.xlsx"))
    assert PendingFileChoiceExpiryPolicy.still_engaged("договор поставки полностью", choice) is True


def test_dismiss_copy_for_reoffer_cap_and_defer_ttl() -> None:
    from palatium_ai.domain.hitl.copy import HitlCopyPolicy

    exhausted = HitlCopyPolicy.pending_file_choice_dismissed(
        locale="ru-RU",
        file_count=2,
        reason="reoffer_cap",
    )
    assert "не был подтверждён" in exhausted or "напоминаний" in exhausted
    ttl = HitlCopyPolicy.pending_file_choice_dismissed(
        locale="ru-RU",
        file_count=2,
        reason="defer_ttl",
    )
    assert "истёк" in ttl or "времени" in ttl
