# tests/unit/test_slot_answer_relaxed.py

"""Slot answer recognises shipped question even after a short lead-in."""

from __future__ import annotations

from palatium_ai.domain.policies.slot_answer import SlotAnswerPolicy


def test_name_question_after_ack_prefix() -> None:
    answer = SlotAnswerPolicy.resolve(
        prior_assistant_text="Понял. Как к тебе обращаться?",
        user_text="гена",
    )
    assert answer is not None
    assert answer.slot == "user.preferred_name"
    assert answer.value == "гена"


def test_location_question_answer() -> None:
    # Legacy «ты» ask: threads opened before the tone moved to «вы» still hold it, so the
    # resolver recognises both wordings (_LEGACY_LOCATION_ASK_RU) — otherwise «Минск» after
    # it would be re-read as a new intent and the profile would never fill.
    answer = SlotAnswerPolicy.resolve(
        prior_assistant_text="Где ты живёшь?",
        user_text="Минск",
    )
    assert answer is not None
    assert answer.slot == "user.location"
    assert answer.value == "Минск"
