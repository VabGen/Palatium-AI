# tests/unit/test_bare_name_hypothesis.py

"""Bare name without a slot ask: stage inferred, ask «Вас зовут X?», verify only on confirm."""

from __future__ import annotations

from palatium_ai.domain.memory.profile_slots import SLOT_QUESTION_UNCONFIRMED
from palatium_ai.domain.policies.slot_answer import SlotAnswerPolicy


def test_bare_name_candidate_needs_name_invite_prior() -> None:
    prior = "Я пока не знаю, как к вам обращаться. Как вас зовут?"
    assert SlotAnswerPolicy.bare_name_candidate("геннадий", prior_assistant_text=prior) == "геннадий"
    assert SlotAnswerPolicy.bare_name_candidate("геннадий", prior_assistant_text="") is None
    assert SlotAnswerPolicy.bare_name_candidate("Минск", prior_assistant_text="Погода хорошая.") is None
    assert SlotAnswerPolicy.bare_name_candidate("меня зовут геннадий", prior_assistant_text=prior) is None
    assert SlotAnswerPolicy.bare_name_candidate("да", prior_assistant_text=prior) is None


def test_unconfirmed_copy_is_question_not_assertion() -> None:
    ru = SLOT_QUESTION_UNCONFIRMED["user.preferred_name"]["ru"]
    assert ru == "Вас зовут {name}?"
    assert ru.endswith("?")
    assert not ru.endswith(".")


def test_prior_hypothesis_and_ack() -> None:
    prior = "Вас зовут Геннадий?"
    assert SlotAnswerPolicy.prior_is_name_hypothesis(prior)
    assert SlotAnswerPolicy.prior_is_name_hypothesis("Тебя зовут Геннадий?")  # legacy informal
    assert SlotAnswerPolicy.is_name_confirm_ack("да")
    assert SlotAnswerPolicy.is_name_confirm_ack("yes")
    assert not SlotAnswerPolicy.is_name_confirm_ack("геннадий")


def test_restating_name_after_hypothesis_resolves_slot() -> None:
    answer = SlotAnswerPolicy.resolve(
        prior_assistant_text="Вас зовут Геннадий?",
        user_text="геннадий",
    )
    assert answer is not None
    assert answer.slot == "user.preferred_name"
    assert answer.value.casefold() == "геннадий"


def test_denial_after_hypothesis_clears_path() -> None:
    assert SlotAnswerPolicy.denies_stated_name(
        prior_assistant_text="Вас зовут Геннадий?",
        user_text="нет",
    )
