# tests/unit/test_slot_answer_policy.py

"""X1: a short reply to our own slot question is the slot value, not a new intent."""

from __future__ import annotations

import pytest

from palatium_ai.domain.memory.profile_slots import SLOT_QUESTION, SLOT_QUESTION_UNCONFIRMED
from palatium_ai.domain.policies.slot_answer import SlotAnswerPolicy

_RU_QUESTION = SLOT_QUESTION["user.preferred_name"]["ru"]
_EN_QUESTION = SLOT_QUESTION["user.preferred_name"]["en"]


def test_a_short_name_answers_the_name_question() -> None:
    answer = SlotAnswerPolicy.resolve(prior_assistant_text=_RU_QUESTION, user_text="гена")

    assert answer is not None
    assert answer.slot == "user.preferred_name"
    assert answer.value == "гена", "the stored value keeps the user's wording; casing is display"
    assert answer.reason == "slot_question_answer"


def test_the_question_is_recognised_in_another_locale() -> None:
    answer = SlotAnswerPolicy.resolve(prior_assistant_text=_EN_QUESTION, user_text="Gena")

    assert answer is not None
    assert answer.value == "Gena"


def test_the_confirming_form_of_the_question_also_counts() -> None:
    prior = SLOT_QUESTION_UNCONFIRMED["user.preferred_name"]["ru"].format(name="Гена")

    answer = SlotAnswerPolicy.resolve(prior_assistant_text=prior, user_text="гена")

    assert answer is not None
    assert answer.value == "гена"


def test_a_confirming_reply_that_is_not_a_bare_value_is_a_new_turn() -> None:
    prior = SLOT_QUESTION_UNCONFIRMED["user.preferred_name"]["ru"].format(name="Гена")

    assert SlotAnswerPolicy.resolve(prior_assistant_text=prior, user_text="да, гена") is None


def test_a_sentence_is_not_a_name() -> None:
    assert SlotAnswerPolicy.resolve(prior_assistant_text=_RU_QUESTION, user_text="найди документ по договору") is None
    assert SlotAnswerPolicy.resolve(prior_assistant_text=_RU_QUESTION, user_text="меня зовут гена") is None


def test_an_acknowledgement_is_not_a_name() -> None:
    assert SlotAnswerPolicy.resolve(prior_assistant_text=_RU_QUESTION, user_text="да") is None
    assert SlotAnswerPolicy.resolve(prior_assistant_text=_RU_QUESTION, user_text="не знаю") is None
    assert SlotAnswerPolicy.resolve(prior_assistant_text=_RU_QUESTION, user_text="привет") is None


def test_a_question_is_not_a_name() -> None:
    assert SlotAnswerPolicy.resolve(prior_assistant_text=_RU_QUESTION, user_text="а зачем?") is None


def test_no_prior_question_means_no_slot_value() -> None:
    assert SlotAnswerPolicy.resolve(prior_assistant_text=None, user_text="гена") is None
    assert SlotAnswerPolicy.resolve(prior_assistant_text="Чем помочь?", user_text="гена") is None


@pytest.mark.parametrize("value", ("Анна-Мария", "O'Brien", "Гена Петров"))
def test_compound_names_stay_one_value(value: str) -> None:
    answer = SlotAnswerPolicy.resolve(prior_assistant_text=_RU_QUESTION, user_text=value)

    assert answer is not None
    assert answer.value == value


def test_stray_punctuation_and_quotes_are_stripped() -> None:
    answer = SlotAnswerPolicy.resolve(prior_assistant_text=_RU_QUESTION, user_text="«гена».")

    assert answer is not None
    assert answer.value == "гена"
