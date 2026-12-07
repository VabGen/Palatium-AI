# tests/unit/test_extract_admission_profile_capture.py

"""``profile_capture`` annotation (SPEC-005 §11 п.1, D3).

The log defect this closes: «меня зовут геннадий» was a ``social_conversation`` + ``ack_only``
turn, so ``ExtractAdmissionPolicy`` skipped it with ``reason=task_kind:social_conversation`` —
the one turn where the user states a fact about themselves learned nothing. Admission is now
default-allow (D3); the profile predicate no longer opens a closed door, it *names the slot*
on an already-admitted turn.

What is pinned here:

* a stated name / locale / org is annotated with its slot;
* phatic and document-shaped user text is admitted too — the axes are not evidence of "no
  fact", and the extractor (not admission) decides what is durable under ADR-0008;
* the isolation switch (``use_memory=False``) still wins over a stated name;
* the predicate reads the user's words only, so a name inside attachment text cannot enter
  the profile through admission (ADR-0008).
"""

from __future__ import annotations

import pytest

from palatium_ai.domain.policies.extract_admission import (
    PROFILE_CAPTURE_REASON_PREFIX,
    PROFILE_SLOT_REASON_PREFIX,
    ExtractAdmissionPolicy,
)

_SOCIAL = "social_conversation"


def _decide(text: str, *, task_kind: str = _SOCIAL, strategy: str = "ack_only", use_memory: bool = True):
    return ExtractAdmissionPolicy.decide(
        task_kind=task_kind,
        strategy=strategy,
        use_memory=use_memory,
        user_text=text,
    )


@pytest.mark.parametrize(
    "text, slot",
    (
        ("меня зовут геннадий", "user.preferred_name"),
        ("Меня зовут Геннадий!", "user.preferred_name"),
        ("зови меня Гена", "user.preferred_name"),
        ("обращайся ко мне по имени", "user.preferred_name"),
        ("my name is Alex", "user.preferred_name"),
        ("Call me Alex, please", "user.preferred_name"),
        ("пиши по-русски", "user.locale"),
        ("отвечай, пожалуйста, на английском", "user.locale"),
        ("reply to me in Russian", "user.locale"),
        ("я работаю в Ромашка", "user.org"),
        ("наша компания — Ромашка", "user.org"),
        ("I work at Romashka", "user.org"),
        ("я живу в минске", "user.location"),
        ("живу в городе Гродно", "user.location"),
        ("I live in Minsk", "user.location"),
    ),
)
def test_stated_profile_fact_admits_extract_on_a_denied_turn(text: str, slot: str) -> None:
    decision = _decide(text)

    assert decision.admit is True
    assert decision.reason == f"{PROFILE_CAPTURE_REASON_PREFIX}{slot}"


def test_the_reason_carries_the_slot_not_the_users_words() -> None:
    """The reason becomes a metric/log label: user text must not leak into it."""
    decision = _decide("меня зовут геннадий")

    assert "геннадий" not in decision.reason.lower()
    assert len(decision.reason) <= 64


@pytest.mark.parametrize(
    "text",
    (
        "а можно покороче?",
        "и что дальше",
        "как меня зовут?",
        # Document-shaped text typed by the user is still the user's words: admission does
        # not read attachments (ADR-0008), and the extractor writes under its own scan/PII
        # gate. Refusing here would be an axis/phrase rule, not an admission fact (D3).
        "В договоре указан Иванов И.И., 1980 года рождения",
        "файл называется «моя компания.pdf»",
    ),
)
def test_short_or_user_typed_text_is_admitted_by_default(text: str) -> None:
    """Оси не доказывают, что факта нет (D3): отказ по «светскому» ходу — это амнезия."""
    decision = _decide(text)

    assert decision.admit is True
    assert decision.reason == "admitted"


@pytest.mark.parametrize("text", ("спасибо", "привет!", "как у тебя дела?"))
def test_pure_small_talk_is_the_second_content_denial(text: str) -> None:
    """A line made only of greeting/politeness words cannot carry a fact a turn recalls.

    Live 2026-11-30: the nightly extract burned one MemoryKeeper call per «привет».
    The deny names that structural fact instead of the turn's topic or axes (055/D3).
    """
    decision = _decide(text)

    assert decision.admit is False
    assert decision.reason == "phatic_without_content"


def test_an_empty_turn_is_the_one_content_denial() -> None:
    """Нет слов пользователя — нет и факта: единственный честный отказ по содержанию."""
    decision = _decide("   ")

    assert decision.admit is False
    assert decision.reason == "no_user_text"


def test_isolation_switch_beats_a_stated_name() -> None:
    decision = _decide("меня зовут геннадий", use_memory=False)

    assert decision.admit is False
    assert decision.reason == "use_memory_disabled"


def test_profile_signal_also_admits_when_the_denial_came_from_the_strategy_axis() -> None:
    decision = _decide("меня зовут геннадий", task_kind="knowledge_request")

    assert decision.admit is True
    assert decision.reason.startswith(PROFILE_CAPTURE_REASON_PREFIX)


def test_a_substantive_turn_needs_no_profile_signal() -> None:
    decision = ExtractAdmissionPolicy.decide(task_kind="knowledge_request", strategy="retrieve", user_text="сравни файлы")

    assert decision.admit is True
    assert decision.reason == "admitted"


def test_unknown_axes_still_admit_even_without_a_signal() -> None:
    """Fail-open on absent axes is existing behaviour and must stay (a caller may not classify)."""
    decision = ExtractAdmissionPolicy.decide(task_kind=None, strategy=None)

    assert decision.admit is True


def test_clarification_turn_with_a_stated_name_is_admitted() -> None:
    decision = _decide("меня зовут геннадий", task_kind="clarification_needed", strategy="clarify")

    assert decision.admit is True
    assert decision.reason == f"{PROFILE_CAPTURE_REASON_PREFIX}user.preferred_name"


def test_signal_lookup_is_pure_and_case_insensitive() -> None:
    assert ExtractAdmissionPolicy.profile_capture_signal("МЕНЯ ЗОВУТ ГЕННАДИЙ") == "user.preferred_name"
    assert ExtractAdmissionPolicy.profile_capture_signal("MY NAME IS ALEX") == "user.preferred_name"
    assert ExtractAdmissionPolicy.profile_capture_signal("просто текст") is None


# ── X2: the resolved slot answer is a stated fact, not a phatic turn ──────────────


@pytest.mark.parametrize("task_kind", ("social_conversation", "identity_question", "clarification_needed"))
def test_a_resolved_slot_answer_is_admitted_on_the_denied_kinds(task_kind: str) -> None:
    """X2: «гена» after our own question carries no signal phrase but is a fact.

    Without this axis the turn was skipped as phatic, so the value the user just gave us
    never reached extract — while the slot write itself already happened.
    """
    decision = ExtractAdmissionPolicy.decide(
        task_kind=task_kind,
        strategy="format_only",
        user_text="гена",
        slot_answer="user.preferred_name",
    )

    assert decision.admit is True
    assert decision.reason == f"{PROFILE_SLOT_REASON_PREFIX}user.preferred_name"


def test_the_slot_axis_does_not_override_the_isolation_switch() -> None:
    decision = ExtractAdmissionPolicy.decide(
        task_kind="social_conversation",
        strategy="format_only",
        use_memory=False,
        user_text="гена",
        slot_answer="user.preferred_name",
    )

    assert decision.admit is False
    assert decision.reason == "use_memory_disabled"


def test_a_substantive_turn_is_admitted_without_the_slot_axis() -> None:
    decision = ExtractAdmissionPolicy.decide(
        task_kind="knowledge_request",
        strategy="retrieve_then_reason",
        user_text="сделай разбор",
        slot_answer=None,
    )

    assert decision.admit is True
    assert decision.reason == "admitted"
