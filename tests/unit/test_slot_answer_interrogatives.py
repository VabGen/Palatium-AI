# tests/unit/test_slot_answer_interrogatives.py

"""Interrogatives / «?» never become preferred_name; wrong asserted name erases on denial."""

from __future__ import annotations

import pytest

from palatium_ai.application.services.memory_write_service import MemoryWriteService
from palatium_ai.domain.memory.namespaces import user_namespace
from palatium_ai.domain.memory.profile_facts import profile_entry_key
from palatium_ai.domain.memory.profile_slots import SLOT_QUESTION
from palatium_ai.domain.policies.slot_answer import SlotAnswerPolicy
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort

_RU_NAME_Q = SLOT_QUESTION["user.preferred_name"]["ru"]
_EN_NAME_Q = SLOT_QUESTION["user.preferred_name"]["en"]


@pytest.mark.parametrize(
    "text",
    (
        "где",
        "когда",
        "кто",
        "почему",
        "а где я живу",
        "where",
        "when",
        "who",
        "why",
        "де",
        "коли",
        "хто",
        "чому",
        "а де я живу",
        "где?",
        "Where do I live?",
    ),
)
def test_interrogatives_are_never_nominal_names(text: str) -> None:
    assert SlotAnswerPolicy.is_interrogative_text(text) is True
    assert SlotAnswerPolicy.nominal_value(text) is None
    assert SlotAnswerPolicy.resolve(prior_assistant_text=_RU_NAME_Q, user_text=text) is None
    assert SlotAnswerPolicy.resolve(prior_assistant_text=_EN_NAME_Q, user_text=text) is None


@pytest.mark.parametrize("text", ("ага", "угу", "да", "нет", "ok"))
def test_non_name_replies_secondary_reject(text: str) -> None:
    assert SlotAnswerPolicy.is_interrogative_text(text) is False
    assert SlotAnswerPolicy.nominal_value(text) is None
    assert SlotAnswerPolicy.resolve(prior_assistant_text=_RU_NAME_Q, user_text=text) is None


def test_real_name_still_answers_open_addressing_slot() -> None:
    answer = SlotAnswerPolicy.resolve(prior_assistant_text=_RU_NAME_Q, user_text="гена")
    assert answer is not None
    assert answer.slot == "user.preferred_name"
    assert answer.value == "гена"


def test_name_without_open_slot_is_not_captured_by_slot_answer() -> None:
    assert SlotAnswerPolicy.resolve(prior_assistant_text="Чем помочь?", user_text="гена") is None
    assert SlotAnswerPolicy.resolve(prior_assistant_text="Тебя зовут Гена.", user_text="гена") is None


@pytest.mark.asyncio()
async def test_denial_after_wrong_asserted_name_clears_slot() -> None:
    store = InMemoryMemoryPort()
    writer = MemoryWriteService(store)
    user_id = "user-deny-name"
    assert await writer.put_profile_slot(
        user_id=user_id,
        thread_id="t1",
        slot="user.preferred_name",
        value="Где",
    )
    assert await store.get(namespace=user_namespace(user_id), key=profile_entry_key("user.preferred_name"))

    assert SlotAnswerPolicy.denies_stated_name(
        prior_assistant_text="Тебя зовут Где.",
        user_text="нет",
    )
    cleared = await writer.clear_profile_slot(user_id=user_id, slot="user.preferred_name", thread_id="t1")
    assert cleared is True
    assert await store.get(namespace=user_namespace(user_id), key=profile_entry_key("user.preferred_name")) is None


def test_denial_predicate_ignores_open_slot_question() -> None:
    assert (
        SlotAnswerPolicy.denies_stated_name(
            prior_assistant_text=_RU_NAME_Q,
            user_text="нет",
        )
        is False
    )
