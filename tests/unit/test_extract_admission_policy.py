# tests/unit/test_extract_admission_policy.py

"""Extract admission contract (060, 055, D3): default allow, explicit deny list.

Улика 18.11–21.11: `memory_extract.skipped reason=task_kind:social_conversation`
(`format_only`), `task_kind:identity_question` (`memory_lookup`),
`task_kind:clarification_needed` (`clarify`) — на том самом ходу, где пользователь
назвал имя. Оси описывают форму ответа, а не доказывают, что пользователь ничего о
себе не сказал. Поэтому запись разрешена ПО УМОЛЧАНИЮ, а запрет — явный список
структурных фактов о ходе (нет слов пользователя, машинный конверт клика по карточке,
выключенная память). Оси, длина и списки фраз запретом быть не могут (055).
"""

from __future__ import annotations

import pytest

from palatium_ai.domain.hitl.choice_resume import ChoiceResumePolicy, HitlChoiceSelection
from palatium_ai.domain.policies import ExtractAdmissionDecision, ExtractAdmissionPolicy

#: Оси, на которых admission раньше отказывал. Ни одна не доказывает, что факта нет.
_AXES = (
    ("social_conversation", "format_only"),
    ("social_conversation", "ack_only"),
    ("identity_question", "memory_lookup"),
    ("clarification_needed", "clarify"),
    ("knowledge_request", "ack_only"),
    ("knowledge_request", "format_only"),
)


@pytest.mark.parametrize("task_kind, strategy", _AXES)
def test_an_axis_pair_never_denies_a_turn_where_the_user_spoke(task_kind: str, strategy: str) -> None:
    """Вчерашний отказ по осям — это амнезия: имя приходит именно на «светском» ходу."""
    decision = ExtractAdmissionPolicy.decide(
        task_kind=task_kind,
        strategy=strategy,
        user_text="спасибо, дальше сам",
    )

    assert decision.admit is True
    assert decision.reason == "admitted"


def test_the_deny_list_is_explicit_and_every_reason_is_justified() -> None:
    """Запрет — короткий список с обоснованием, а не набор осей без объяснения."""
    deny = ExtractAdmissionPolicy.DENY_REASONS

    assert set(deny) == {
        "use_memory_disabled",
        "no_user_text",
        "choice_payload",
        "phatic_without_content",
    }
    for reason, justification in deny.items():
        assert justification.strip(), f"у причины {reason} нет обоснования"
        assert len(reason) <= 64, "reason уходит в метку метрики и лог"


@pytest.mark.parametrize("task_kind", ("knowledge_request", "multi_step_workflow", "tool_execution"))
def test_substantive_kinds_are_admitted(task_kind: str) -> None:
    decision = ExtractAdmissionPolicy.decide(
        task_kind=task_kind,
        strategy="retrieve_then_reason",
        user_text="сравни условия аренды",
    )

    assert decision.admit is True
    assert decision.reason == "admitted"


def test_missing_axes_admit() -> None:
    """Absent classification must not silently stop learning from a turn (fail-open)."""
    assert ExtractAdmissionPolicy.decide(task_kind=None, strategy=None).admit is True
    assert ExtractAdmissionPolicy.decide(task_kind="", strategy="").admit is True


def test_a_turn_without_user_words_is_denied() -> None:
    """Единственный честный отказ по содержанию: слов пользователя нет вообще.

    Тогда факта не могло быть: писать нечего, а вызов MemoryKeeper оплачивать не за что.
    """
    decision = ExtractAdmissionPolicy.decide(
        task_kind="social_conversation",
        strategy="format_only",
        user_text="   ",
    )

    assert decision == ExtractAdmissionDecision(admit=False, reason="no_user_text")


def test_a_machine_choice_envelope_is_not_a_statement() -> None:
    """Клик по HITL-карточке — машинный конверт, а не слова пользователя (ADR 0008).

    Без этого запрета каждый клик покупал бы извлечение по служебной строке и мог
    записать в память «пользователь выбрал вариант 2» как факт о человеке.
    """
    envelope = ChoiceResumePolicy.graph_user_text(
        HitlChoiceSelection(
            action_id="act-1",
            label="По формату",
            resume_kind="format",
            option_kind="format",
        ),
    )

    decision = ExtractAdmissionPolicy.decide(
        task_kind="social_conversation",
        strategy="format_only",
        user_text=envelope,
    )

    assert decision == ExtractAdmissionDecision(admit=False, reason="choice_payload")


def test_short_substantive_turn_is_admitted() -> None:
    """A short preference ("отвечай по-русски") is recallable; length is not the signal."""
    decision = ExtractAdmissionPolicy.decide(task_kind="knowledge_request", strategy="reason_only")

    assert decision.admit is True


def test_use_memory_false_blocks_extract() -> None:
    """W11 Temporary/Unpersonalized: hide durable write without deleting Medium."""
    decision = ExtractAdmissionPolicy.decide(
        task_kind="knowledge_request",
        strategy="retrieve_then_reason",
        user_text="меня зовут геннадий",
        use_memory=False,
    )
    assert decision == ExtractAdmissionDecision(admit=False, reason="use_memory_disabled")


def test_every_reason_returned_is_in_the_declared_vocabulary() -> None:
    """Причина решения — из объявленного словаря: метрики не получают ad-hoc метки."""
    admitted_reasons = {"admitted"}
    prefixes = ("profile_capture:", "profile_slot:")

    cases = (
        ("меня зовут геннадий", True),
        ("спасибо", False),
        ("", False),
    )
    for text, expected_admit in cases:
        decision = ExtractAdmissionPolicy.decide(
            task_kind="social_conversation",
            strategy="format_only",
            user_text=text,
        )
        assert decision.admit is expected_admit, text
        if decision.admit:
            assert decision.reason in admitted_reasons or decision.reason.startswith(prefixes), decision.reason
        else:
            assert decision.reason in ExtractAdmissionPolicy.DENY_REASONS, decision.reason


@pytest.mark.parametrize(
    "text",
    (
        "привет",
        "Привет!",
        "как у тебя дела?",
        "как дела",
        "спасибо!",
        "добрый день",
        "ок, спасибо",
        "пока",
        "🙂",
        "hi, how are you?",
    ),
)
def test_small_talk_does_not_buy_a_memory_extraction(text: str) -> None:
    """Live 2026-11-30: every «привет» paid a MemoryKeeper call over the last window.

    The deny names a structural fact — every word is greeting/thanks/politeness — not the
    turn's topic, length or axes (055). An axis-based denial is what made the name turn
    amnesic, and it is still absent: a fact-carrying social turn is admitted below.
    """
    decision = ExtractAdmissionPolicy.decide(
        task_kind="social_conversation",
        strategy="format_only",
        user_text=text,
    )

    assert decision == ExtractAdmissionDecision(admit=False, reason="phatic_without_content")


@pytest.mark.parametrize(
    "text",
    (
        "привет, меня зовут геннадий",
        "зови меня гена",
        "привет! я работаю в Стройинвест",
        "спасибо, дальше сам",
        "мне 42 года",
        "не согласен, срок другой",
        "пиши по-русски",
    ),
)
def test_one_piece_of_content_keeps_the_turn_admitted(text: str) -> None:
    """The phatic deny is vocabulary, not a gate on social turns: one fact admits."""
    decision = ExtractAdmissionPolicy.decide(
        task_kind="social_conversation",
        strategy="format_only",
        user_text=text,
    )

    assert decision.admit is True, text
