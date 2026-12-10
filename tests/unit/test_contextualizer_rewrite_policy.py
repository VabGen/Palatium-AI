# tests/unit/test_contextualizer_rewrite_policy.py

"""Шаг 1.12: подготовленное правило «переписывать только если не самодостаточно».

Правило НЕ подключено к Contextualizer (владелец применит в шаге 2), поэтому тесты
фиксируют только чистую политику: никаких портов, никакого I/O.
"""

from __future__ import annotations

import pytest

from palatium_ai.domain.policies.contextualizer_rewrite import (
    ELLIPTICAL_ASK_CONTENT_TOKENS,
    RewriteAcceptance,
    RewriteAcceptancePolicy,
)

_SELF_CONTAINED_ASK = (
    "Подготовь сводную таблицу по обращениям граждан за квартал: "
    "категории, количество, средний срок рассмотрения, исполнитель по каждому делу."
)


def _decide(raw: str, rewritten: str, *, prior: bool = True, kind: str = "new_topic") -> RewriteAcceptance:
    return RewriteAcceptancePolicy.decide(
        raw_ask=raw,
        rewritten=rewritten,
        has_assistant_prior=prior,
        continuation_kind=kind,
    )


def test_self_contained_new_topic_keeps_user_words() -> None:
    """G2: «сравни … с файлом договор» дописано к самодостаточной просьбе — берём слова пользователя."""
    rewritten = _SELF_CONTAINED_ASK + " Сравни предоставленные данные с файлом «договор»."
    decision = _decide(_SELF_CONTAINED_ASK, rewritten)

    assert decision.accept is False
    assert decision.reason.startswith("self_contained:")


def test_self_contained_balloon_is_named_in_reason() -> None:
    """Раздувание самодостаточного хода даёт отдельную причину для телеметрии шага 2."""
    rewrite = (
        _SELF_CONTAINED_ASK
        + (
            " Дополнительно укажи реквизиты сторон, предмет, сроки оплаты, ответственность сторон,"
            " порядок расторжения, комментарии согласующих и приложи протокол разногласий."
        )
        * 2
    )
    decision = _decide(_SELF_CONTAINED_ASK, rewrite)

    assert decision.accept is False
    assert decision.reason == "self_contained:ballooned"


def test_self_contained_rewrite_without_balloon_is_still_rejected() -> None:
    """Правило владельца: самодостаточный ход не переписывается вообще, даже без раздувания."""
    decision = _decide(
        "Подготовь сводную таблицу по обращениям граждан за квартал, категории и сроки.",
        "Сделай сводную таблицу по обращениям граждан за квартал: категории и сроки.",
    )

    assert decision.accept is False
    assert decision.reason == "self_contained:new_topic"


def test_continuation_of_prior_answer_is_rewritten() -> None:
    """Продолжение опирается на предыдущий ответ — переписывание обязательно."""
    decision = _decide(
        "А по второму району?",
        "Сравни со вторым районом из прошлого ответа и добавь строку в таблицу.",
        kind="answer",
    )

    assert decision.accept is True
    assert decision.reason == "prior_dependent:answer"


def test_short_elliptical_follow_up_is_rewritten() -> None:
    short = "Продолжай."
    decision = _decide(short, "Продолжи подготовку сводной таблицы по обращениям граждан.")

    assert decision.accept is True
    assert decision.reason == "elliptical_follow_up"


def test_elliptical_threshold_is_structural_not_phrase_listed() -> None:
    """Порог эллипсиса — число содержательных основ, а не список разрешённых фраз."""
    assert ELLIPTICAL_ASK_CONTENT_TOKENS == 3
    # Две основы — эллипсис, независимо от формулировки.
    assert _decide("Исправь сроки.", "Исправь сроки рассмотрения в таблице.").accept is True


def test_first_turn_without_prior_never_uses_rewrite() -> None:
    decision = _decide(_SELF_CONTAINED_ASK, "Другая формулировка.", prior=False)

    assert decision.accept is False
    assert decision.reason == "no_assistant_prior"


def test_unchanged_rewrite_is_accepted_and_empty_is_rejected() -> None:
    assert _decide("Сделай сводку.", "Сделай сводку.").accept is True
    assert _decide("Сделай сводку.", "   ").reason == "empty_rewrite"


@pytest.mark.parametrize("kind", ("answer", "format", "clarify"))
def test_all_prior_dependent_kinds_are_accepted(kind: str) -> None:
    decision = _decide("Сделай по-другому.", "Переделай сводку в табличный вид.", kind=kind)

    assert decision.accept is True
    assert decision.reason == f"prior_dependent:{kind}"
