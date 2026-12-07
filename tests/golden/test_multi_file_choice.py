# tests/golden/test_multi_file_choice.py

"""Golden: what the user actually sees when the dialog holds several files (SPEC-002 §8).

Three behaviours were "working" in the 2026-11 audit and still produced the wrong screen:

1. a two-file dialog answered a question about one file without asking — the resolver
   silently returned the single *other* candidate;
2. the card listed every upload, including files the ask never touched, so picking the
   right one meant reading the whole dialog back;
3. the same set came back in registry order, so nothing on the card suggested which file
   the ask was actually about.

The assertions below are over the card's *visible* surface (labels, order, count), built by
the same ``FileChoiceCardPolicy`` the HITL flow calls. No model runs: this is a matrix over
the deterministic part, which is why it can gate every push.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from palatium_ai.application.orchestration.policy import resolver_config
from palatium_ai.domain.hitl.file_choice import FileChoiceCardPolicy, PendingFileChoice
from palatium_ai.domain.policies.file_reference import FileRefCandidate, FileReferencePolicy
from palatium_ai.domain.policies.pending_file_choice import PendingFileChoicePolicy

_NOW = datetime(2026, 11, 19, 12, 0, tzinfo=UTC)
_NAMES = ("Обращение.docx", "заявка_сведения_СЭД.docx", "СФОТ_Банки.pdf")


def _files(count: int) -> tuple[FileRefCandidate, ...]:
    return tuple(
        FileRefCandidate(
            attachment_id=uuid4(),
            filename=_NAMES[index],
            created_at=_NOW - timedelta(days=index),
        )
        for index in range(count)
    )


def _card_labels(resolution: object) -> tuple[str, ...]:
    """Labels in the order the card renders them — the only part a user can see."""
    names = FileChoiceCardPolicy.distinct_names(resolution.candidates)  # type: ignore[attr-defined]
    return tuple(action.label for action in FileChoiceCardPolicy.build_actions(names))


def test_a_two_file_dialog_asks_instead_of_picking_one() -> None:
    """Case 1: nothing in the ask names a file, so the screen must be a question."""
    files = _files(2)

    resolution = FileReferencePolicy.resolve(files, hint_text="перечитай этот файл", cfg=resolver_config(), now=_NOW)

    assert resolution.status == "ambiguous"
    assert resolution.attachment_id is None, "no silent pick: the user chooses"
    assert _card_labels(resolution) == _NAMES[:2]


def test_the_card_offers_only_the_files_the_ask_named() -> None:
    """Case 2: two of three files are named — the third is not an option."""
    files = _files(3)

    resolution = FileReferencePolicy.resolve(
        files,
        hint_text="сравни Обращение и СФОТ_Банки",
        cfg=resolver_config(),
        now=_NOW,
    )

    assert resolution.status == "ambiguous"
    assert _card_labels(resolution) == (_NAMES[0], _NAMES[2])
    assert _NAMES[1] not in _card_labels(resolution)


def test_the_active_document_leads_the_card() -> None:
    """Case 3: the dialog's current document is listed first when the ask names none."""
    files = _files(3)
    active = files[2].attachment_id

    resolution = FileReferencePolicy.resolve(
        files,
        hint_text="перечитай этот файл",
        active_document_id=active,
        cfg=resolver_config(),
        now=_NOW,
    )

    assert resolution.status == "ambiguous"
    assert _card_labels(resolution) == (_NAMES[2], _NAMES[0], _NAMES[1])


def test_a_named_file_is_read_without_a_card() -> None:
    """The card is for ambiguity only: one named file is not a choice."""
    files = _files(3)

    resolution = FileReferencePolicy.resolve(files, hint_text="Обращение", cfg=resolver_config(), now=_NOW)

    assert resolution.status == "resolved"
    assert resolution.filename == _NAMES[0]
    assert not FileChoiceCardPolicy.mintable(resolution.candidates), "a resolved turn shows no card"


def test_a_topical_ask_offers_the_files_whose_text_matches() -> None:
    """Case 4 (2026-11-23): «файл про иван-чай» with two topical hits must be a card.

    The screen is the same question as case 2 — but the evidence is the derived/OCR text,
    not the file names. When this reason was not card-mintable, the refusal stayed prose
    and the user's follow-up («файл про иван чай один») bound to nothing.
    """
    uploaded = _NOW
    files = (
        FileRefCandidate(
            attachment_id=uuid4(),
            filename="ht_1-5.webp",
            search_text="Иван-чай: оптовые цены выросли с 1500 до 3000 рублей",
            created_at=uploaded,
        ),
        FileRefCandidate(
            attachment_id=uuid4(),
            filename="скан_2.png",
            search_text="Иван-чай в рознице: 3000-5000 рублей",
            created_at=uploaded - timedelta(days=1),
        ),
        FileRefCandidate(
            attachment_id=uuid4(),
            filename="Заявление об увеличении исковых требований.docx",
            created_at=uploaded - timedelta(days=2),
        ),
    )

    resolution = FileReferencePolicy.resolve(
        files,
        hint_text="дай информацию из текста файла про иван чай",
        cfg=resolver_config(),
        now=_NOW,
    )

    assert resolution.status == "ambiguous"
    assert resolution.reason == "several_content_matches"
    assert FileReferencePolicy.is_file_choice(resolution) is True
    assert _card_labels(resolution) == ("ht_1-5.webp", "скан_2.png")
    assert "Заявление об увеличении исковых требований.docx" not in _card_labels(resolution)


@pytest.mark.parametrize("count", (0, 1))
def test_a_dialog_that_cannot_be_ambiguous_never_shows_a_card(count: int) -> None:
    files = _files(count)

    resolution = FileReferencePolicy.resolve(files, hint_text="перечитай этот файл", cfg=resolver_config())

    assert resolution.status != "ambiguous"
    assert not FileChoiceCardPolicy.mintable(resolution.candidates)


def test_the_card_can_be_answered_by_the_numbering_it_shows() -> None:
    """Case 5 (2026-11-23): a worded answer must mean the button the user is looking at.

    Screenshot 3: after the card, «файл про иван чай один» fell through to prose and the
    file was lost. The card's order is the only numbering the user can see, so the words
    are read against exactly that list — same names, same order, no re-ranking.
    """
    files = _files(3)
    resolution = FileReferencePolicy.resolve(files, hint_text="перечитай этот файл", cfg=resolver_config(), now=_NOW)
    labels = _card_labels(resolution)
    ordered = tuple(next(item for item in files if item.filename == name) for name in labels)
    pending = FileChoiceCardPolicy.pending_from_actions(FileChoiceCardPolicy.build_actions(labels))

    assert pending is not None
    picked = PendingFileChoicePolicy.select(pending, ordered, user_text="перечитай второй файл")

    assert picked is not None
    assert picked.candidate.filename == labels[1]
    assert picked.reason == "pending_choice_ordinal"


def test_a_sentence_about_something_else_does_not_answer_the_card() -> None:
    """«за 3 минуты» is not «третий файл»: without that, a price could pick a file."""
    files = _files(3)
    pending = PendingFileChoice(names=_NAMES)
    ordered = tuple(item for item in files if item.filename in _NAMES)

    assert PendingFileChoicePolicy.select(pending, ordered, user_text="за 3 минуты") is None


def test_two_contracts_question_on_b_then_elliptical_srok_stays_on_b() -> None:
    """Alive golden: two contracts → ask about B → «а срок?» still binds B (not A, not a card).

    End-to-end over the same policies the turn uses: last-mentioned sticky from *user*
    turns, then elliptical continue via ``active_document_continue``. No LLM.
    """
    from palatium_ai.domain.policies.file_reference import last_mentioned_attachment_id

    contract_a = FileRefCandidate(
        attachment_id=uuid4(),
        filename="Договор_А.docx",
        created_at=_NOW - timedelta(days=1),
    )
    contract_b = FileRefCandidate(
        attachment_id=uuid4(),
        filename="Договор_Б.docx",
        created_at=_NOW,
    )
    files = (contract_a, contract_b)
    user_turns = (
        "сравни оба договора",
        "что в Договор_Б.docx по сторонам",
    )

    sticky = last_mentioned_attachment_id(files, user_turns)
    assert sticky == contract_b.attachment_id

    follow_up = FileReferencePolicy.resolve(
        files,
        hint_text="а срок?",
        active_document_id=sticky,
        cfg=resolver_config(),
        now=_NOW,
    )

    assert follow_up.status == "resolved"
    assert follow_up.attachment_id == contract_b.attachment_id
    assert follow_up.filename == "Договор_Б.docx"
    assert follow_up.reason == "active_document_continue"
    assert not FileChoiceCardPolicy.mintable(follow_up.candidates), "elliptical follow-up must not remint a card"
