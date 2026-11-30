"""Contract: HITL cards never print our protocol grammar (V1/S4, 050, 055).

A card is chrome around user text, and three of its four text sources are *not* catalogue
copy: the option synthesizer writes choice labels and the framing line, a tool call writes
the argument quoted in an approval body, and a file-choice card is titled with file names.
The document boundary (F21/F23) never sees the card — it is minted, stored, and then served
by the ``result`` frame, the persisted turn and the capability GET.

Two measured failures this pins:

* a synthesized label reached the button verbatim (``<hitl-action …/>Да``);
* a tag inside a quoted tool argument was cut by the quote helper at its own ``"`` and the
  body printed the fragment ``«"<hitl-action»`` — half a tag, which is still our grammar.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from palatium_ai.application.services.hitl_service import HitlService
from palatium_ai.application.services.intent_turn_helpers import assistant_turn_payload, stream_result_frame
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.content import ActionSpec, ContentDocument, DocumentMeta, ParagraphBlock
from palatium_ai.domain.hitl.copy import HitlCopyPolicy
from palatium_ai.domain.hitl.option_synthesis import DiscreteChoiceSynthesisPolicy
from palatium_ai.domain.policies.hitl_markup import contains_hitl_markup
from palatium_ai.infrastructure.hitl.memory_store import InMemoryHitlCardStore

HITL_TEST_HMAC = "unit-test-hitl-hmac-key-32bytes!!"
ACTION_TAG = '<hitl-action kind="confirm" label="Отправить"/>'
CHOICE_TAG = '<hitl-choice options=\'["Да","Нет"]\'/>'


def _service() -> HitlService:
    return HitlService(
        InMemoryHitlCardStore(),
        signing_secret=HITL_TEST_HMAC,
        manager_roles=frozenset({"manager", "admin"}),
    )


def _action(action_id: str, label: str) -> ActionSpec:
    return ActionSpec(action_id=action_id, label=label, kind="custom")


def _document() -> ContentDocument:
    return ContentDocument(
        locale="ru-RU",
        title=None,
        blocks=(ParagraphBlock(text="Выберите, что уточнить."),),
        meta=DocumentMeta(confidence=0.85),
    )


# ---- the synthesizer writes model text into labels and framing -------------


def test_synthesized_labels_and_framing_lose_the_grammar() -> None:
    document = DiscreteChoiceSynthesisPolicy.merge_actions_into_document(
        None,
        (_action("a", f"{ACTION_TAG}Да"), _action("b", "Нет")),
        framing_text=f"{ACTION_TAG}Какой вариант?",
        locale="ru-RU",
    )

    assert document.title == "Какой вариант?"
    assert document.blocks[0].text == "Какой вариант?"  # type: ignore[union-attr]
    assert [action.label for action in document.actions] == ["Да", "Нет"]
    assert not contains_hitl_markup(document.plain_text())


def test_existing_document_title_is_cleaned_too() -> None:
    document = DiscreteChoiceSynthesisPolicy.merge_actions_into_document(
        _document().model_copy(update={"title": f"{CHOICE_TAG}Уточнение"}),
        (_action("a", "Да"), _action("b", "Нет")),
    )

    assert document.title == "Уточнение"


def test_option_that_was_only_markup_is_dropped_not_padded() -> None:
    """A blank button would fake a choice; the document boundary drops such actions too."""
    document = DiscreteChoiceSynthesisPolicy.merge_actions_into_document(
        None,
        (_action("a", ACTION_TAG), _action("b", "Да"), _action("c", "Нет")),
    )

    assert [action.action_id for action in document.actions] == ["b", "c"]


def test_a_menu_with_fewer_than_two_named_options_is_refused() -> None:
    """The policy keeps its documented contract instead of minting a one-button menu."""
    with pytest.raises(ValueError, match="at least 2 options"):
        DiscreteChoiceSynthesisPolicy.merge_actions_into_document(
            None,
            (_action("a", ACTION_TAG), _action("b", "Да")),
        )


def test_usable_actions_is_idempotent_and_keeps_clean_objects() -> None:
    clean = _action("a", "Да")
    dirty = _action("b", f"{ACTION_TAG}Нет")

    first = DiscreteChoiceSynthesisPolicy.usable_actions((clean, dirty))

    assert first[0] is clean
    assert first[1].label == "Нет"
    assert DiscreteChoiceSynthesisPolicy.usable_actions(first) == first


def test_angle_bracket_prose_in_a_label_survives() -> None:
    """Positive control: ``a < b`` is ordinary prose, not a marker."""
    actions = DiscreteChoiceSynthesisPolicy.usable_actions((_action("a", "Если a < b"),))

    assert actions[0].label == "Если a < b"


# ---- a tool argument quoted into the approval body ------------------------


def test_tool_approval_body_never_quotes_the_grammar() -> None:
    copy = HitlCopyPolicy.tool_approval(
        locale="ru-RU",
        server_name="platform",
        tool_name="save_memory",
        side_effect="write",
        argument_preview=f'text="{ACTION_TAG}Встреча 5 мая"',
    )

    assert ACTION_TAG not in copy.body
    assert "<hitl" not in copy.body.casefold()


def test_tool_approval_body_keeps_the_plain_argument() -> None:
    copy = HitlCopyPolicy.tool_approval(
        locale="ru-RU",
        server_name="platform",
        tool_name="save_memory",
        side_effect="write",
        argument_preview='text="Встреча 5 мая"',
    )

    assert "Встреча" in copy.body


# ---- the mint, which is what the three carriers actually serve -------------


@pytest.mark.asyncio()
async def test_choice_card_labels_and_title_are_clean_at_mint() -> None:
    card = await _service().create_choice_card(
        thread_id="th-1",
        task_id="t-1",
        title=f"{ACTION_TAG}Что уточнить?",
        body=f"{CHOICE_TAG}Выберите один",
        actions=(_action("a", f"{ACTION_TAG}Да"), _action("b", "Нет")),
        locale="ru-RU",
    )

    assert card.title == "Что уточнить?"
    assert card.body == "Выберите один"
    assert [option.label for option in card.options] == ["Да", "Нет"]


@pytest.mark.asyncio()
async def test_choice_card_title_falls_back_to_catalog_copy() -> None:
    """A title that was only markup has nothing to show; the shipped copy says what it is."""
    card = await _service().create_choice_card(
        thread_id="th-1",
        task_id="t-1",
        title=ACTION_TAG,
        body=None,
        actions=(_action("a", "Да"), _action("b", "Нет")),
        locale="ru-RU",
    )

    assert card.title == HitlCopyPolicy.choice_fallback_title(locale="ru-RU")
    assert not contains_hitl_markup(card.title)


@pytest.mark.asyncio()
async def test_choice_card_drops_an_option_that_was_only_markup() -> None:
    card = await _service().create_choice_card(
        thread_id="th-1",
        task_id="t-1",
        title="Что уточнить?",
        body=None,
        actions=(_action("a", ACTION_TAG), _action("b", "Да"), _action("c", "Нет")),
        locale="ru-RU",
    )

    assert [option.action_id for option in card.options] == ["b", "c"]


@pytest.mark.asyncio()
async def test_a_card_with_no_named_option_is_not_minted() -> None:
    with pytest.raises(ValueError, match="at least one action"):
        await _service().create_choice_card(
            thread_id="th-1",
            task_id="t-1",
            title="Что уточнить?",
            body=None,
            actions=(_action("a", ACTION_TAG),),
            locale="ru-RU",
        )


@pytest.mark.asyncio()
async def test_tool_approval_card_body_is_clean_after_mint() -> None:
    card = await _service().create_tool_approval_card(
        thread_id="th-1",
        task_id="t-1",
        server_name="platform",
        tool_name="save_memory",
        side_effect="write",
        risk_score=0.4,
        argument_preview=f'text="{ACTION_TAG}Встреча"',
        org_id="org-1",
        locale="ru-RU",
    )

    assert card.body is not None
    assert not contains_hitl_markup(card.body)


# ---- the three carriers agree --------------------------------------------


@pytest.mark.asyncio()
async def test_published_card_text_is_clean_on_result_and_persisted_turn() -> None:
    card = await _service().create_choice_card(
        thread_id="th-1",
        task_id="t-1",
        title=f"{ACTION_TAG}Что уточнить?",
        body=f"{CHOICE_TAG}Выберите один",
        actions=(_action("a", f"{ACTION_TAG}Да"), _action("b", "Нет")),
        locale="ru-RU",
    )
    result = FormatterTaskResult(
        task_id="t-1",
        agent_role="formatter",
        status="partial",
        confidence=0.85,
        requires_review=True,
        output=_document(),
        hitl_cards=(card,),
    )

    frame = stream_result_frame(result, task_id="t-1", thread_id="th-1")
    framed = frame["result"]
    assert isinstance(framed, dict)
    result_cards = framed["hitl_cards"]
    assert isinstance(result_cards, list)

    payload = assistant_turn_payload(result)
    assert payload is not None
    persisted_cards = payload["hitl_cards"]
    assert isinstance(persisted_cards, list)

    for cards in (result_cards, persisted_cards):
        assert not contains_hitl_markup(str(cards))
        assert cards[0]["title"] == "Что уточнить?"
        assert [option["label"] for option in cards[0]["options"]] == ["Да", "Нет"]
        assert cards[0]["body"] == "Выберите один"


# ---- what must not be rewritten ------------------------------------------


@pytest.mark.asyncio()
async def test_action_tokens_and_ids_are_untouched() -> None:
    card = await _service().create_choice_card(
        thread_id="th-1",
        task_id="t-1",
        title="Что уточнить?",
        body=None,
        actions=(_action("a", f"{ACTION_TAG}Да"), _action("b", "Нет")),
        locale="ru-RU",
    )

    assert [option.action_id for option in card.options] == ["a", "b"]
    assert all(len(option.action_token) >= 32 for option in card.options)
    assert card.expires_at - card.created_at == timedelta(seconds=15 * 60)
