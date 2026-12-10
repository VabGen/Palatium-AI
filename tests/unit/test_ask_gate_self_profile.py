# tests/unit/test_ask_gate_self_profile.py

"""Шов 3a/3b (владелец, шаг 4): вопрос о себе не тонет в файловом контексте треда.

Три шва одного правила:

* ``_accepted_ask`` — переписывание самодостаточного вопроса о себе не принимается;
* ``_fold_task_state_into_ask`` — открытая цель прошлого хода не подмешивается к
  вопросу о себе (иначе «мой отдел» превращается в «незакрытые пункты … мой отдел»);
* ``ContinuityPolicy.resolve_effective_user_text`` — эффективный запрос остаётся
  словами пользователя (покрыто в ``test_continuity_policy.py``).

Всё это чистые функции: ни портов, ни I/O, ни LLM.
"""

from __future__ import annotations

from palatium_ai.application.orchestration.nodes import (
    _accepted_ask,
    _fold_task_state_into_ask,
    _recent_dialog_context,
)
from palatium_ai.domain.policies.rewrite_coverage import RewriteCoveragePolicy
from palatium_ai.domain.turn.task_state import TaskState


def _coverage(raw: str, rewritten: str) -> object:
    return RewriteCoveragePolicy.inspect(user_text=raw, rewritten=rewritten)


def test_self_profile_ask_keeps_user_words_when_thread_has_files() -> None:
    raw = "мой отдел"
    rewritten = "какие документы по сделке относятся к моему отделу?"
    ask = _accepted_ask(
        task_id="t1",
        raw_ask=raw,
        rewritten=rewritten,
        continuation_kind="answer",
        coverage=_coverage(raw, rewritten),  # type: ignore[arg-type]
        has_assistant_prior=True,
        recent_context="Пользователь: прикладываю документы по сделке.\nАссистент: Вижу файлы.",
    )

    assert ask == raw


def test_real_follow_up_still_gets_the_rewrite() -> None:
    raw = "А по срокам?"
    rewritten = "Сравни сроки оплаты в договоре поставки с прошлым ответом."
    ask = _accepted_ask(
        task_id="t1",
        raw_ask=raw,
        rewritten=rewritten,
        continuation_kind="answer",
        coverage=_coverage(raw, rewritten),  # type: ignore[arg-type]
        has_assistant_prior=True,
        recent_context="Пользователь: что в договоре поставки?\nАссистент: Срок — 30 дней.",
    )

    assert ask == rewritten


def test_self_profile_ask_is_not_folded_into_previous_goal() -> None:
    state = TaskState(
        thread_id="th1",
        user_goal="Прикладываю документы по сделке — посмотри их, пожалуйста.",
        subgoals=(),
    )

    folded = _fold_task_state_into_ask(state, raw_ask="дай мои контакты", effective="дай мои контакты")

    assert folded == "дай мои контакты"


def test_document_ask_is_still_folded_into_previous_goal() -> None:
    state = TaskState(
        thread_id="th1",
        user_goal="Прикладываю документы по сделке — посмотри их, пожалуйста.",
        subgoals=(),
    )

    folded = _fold_task_state_into_ask(state, raw_ask="продолжай", effective="продолжай")

    assert "документы" in folded


def test_recent_dialog_context_is_verbatim_recent_turns_only() -> None:
    class _Turn:
        def __init__(self, text: str) -> None:
            self.text = text

    class _Window:
        turns = (
            _Turn("старый договор аренды"),
            _Turn("старый ответ"),
            _Turn("ещё один старый вопрос про аренду"),
            _Turn("ещё один старый ответ"),
            _Turn("что в договоре поставки?"),
            _Turn("Срок — 30 дней."),
        )

    context = _recent_dialog_context(_Window())

    assert "договоре поставки" in context
    assert "старый договор аренды" not in context
