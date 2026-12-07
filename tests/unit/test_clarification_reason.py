"""S1: a clarify turn asks either the worker's question or the copy for a machine reason.

The seam this pins: the researcher node used to fall back to the literal
«Уточните источник данных или приложите файл.» when the worker said "a source is needed" and
wrote no summary. A sentence authored at the node is (a) copy that ignores the turn's locale
and (b) un-auditable — nothing in the log or state says *why* it was said. The fix carries the
reason, and the copy lives in the two-locale map next to ``mcp_tool_error``.
"""

from __future__ import annotations

from typing import Any

from palatium_ai.application.agents.formatter.messages import clarification_line
from palatium_ai.application.orchestration import nodes, writer
from palatium_ai.domain.agents.researcher import CLARIFICATION_SOURCE_REQUIRED


def _state(**extra: Any) -> dict[str, Any]:
    state: dict[str, Any] = {
        "task_id": "task-clarify",
        "thread_id": "thread-clarify",
        "user_text": "какой срок хранения в договоре?",
        "response_locale": "ru-RU",
    }
    state.update(extra)
    return state


# ── the resolver: data wins, copy follows the locale, nothing means nothing ─────────────


def test_the_workers_own_question_is_never_replaced_by_copy() -> None:
    """``clarification_question`` is data and may quote the user; it outranks the reason."""
    asked = "Какой именно договор сравнить?"

    assert (
        clarification_line(
            "en-US",
            question=asked,
            reason=CLARIFICATION_SOURCE_REQUIRED,
        )
        == asked
    )


def test_a_reason_resolves_to_the_turns_locale() -> None:
    ru = clarification_line("ru-RU", reason=CLARIFICATION_SOURCE_REQUIRED)
    en = clarification_line("en-US", reason=CLARIFICATION_SOURCE_REQUIRED)

    assert "источник" in ru
    assert "source" in en
    assert ru != en


def test_no_question_and_no_reason_is_empty_not_a_placeholder() -> None:
    """I7: a turn with nothing to ask must fail closed downstream, not paint «?»."""
    assert clarification_line("ru-RU") == ""
    assert clarification_line("ru-RU", question="   ", reason="  ") == ""


def test_an_unknown_reason_has_no_copy_and_the_turn_fails_closed() -> None:
    assert clarification_line("ru-RU", reason="no_such_reason") == ""


# ── R2.6: an echoed goal is not a question ──────────────────────────────────────────────


def test_an_echoed_goal_falls_back_to_the_closed_source_question() -> None:
    """The defect: the card asked back exactly what the user already wrote."""
    goal = "какие условия оплаты в договоре?"

    line = clarification_line("ru-RU", question=f"Уточните: {goal}", user_text=goal)

    assert line
    assert "источник" in line
    assert line != f"Уточните: {goal}"


def test_the_fallback_speaks_the_users_language() -> None:
    goal = "what are the payment terms in the contract?"

    line = clarification_line("en-US", question=goal, user_text=goal)

    assert line
    assert "source" in line


def test_an_echo_with_a_reason_uses_the_reason_copy() -> None:
    goal = "какой срок хранения в договоре?"

    line = clarification_line(
        "ru-RU",
        question=goal,
        reason=CLARIFICATION_SOURCE_REQUIRED,
        user_text=goal,
    )

    assert "источник" in line


def test_a_real_narrowing_question_survives_the_echo_filter() -> None:
    """A new choice (period/document/person) is the question; only the goal is the echo."""
    goal = "какие условия оплаты в договоре?"
    asked = "За какой период — 2024 или 2025?"

    line = clarification_line("ru-RU", question=asked, user_text=goal)

    assert line == asked


def test_the_fallback_is_never_empty() -> None:
    """An echo without a reason code must still ask something (the empty-card defect)."""
    from palatium_ai.application.i18n import DECLARED_LOCALES

    for locale in DECLARED_LOCALES:
        line = clarification_line(locale, question="одно и то же", user_text="одно и то же")
        assert line.strip(), f"{locale}: an echoed goal produced an empty clarify card"


# ── the renderers read the reason, not a literal ────────────────────────────────────────


def test_the_formatter_renders_the_reason_copy_without_a_model() -> None:
    rendered = nodes._formatter_clarification_result(_state(clarification_reason=CLARIFICATION_SOURCE_REQUIRED))

    assert rendered is not None
    _update, result = rendered
    assert result.output is not None
    text = result.output.plain_text()
    assert "источник" in text
    assert result.output.locale == "ru-RU"
    assert "Уточните источник данных или приложите файл." not in text, "the retired literal is gone"


def test_the_formatter_renders_the_reason_in_the_turn_locale() -> None:
    rendered = nodes._formatter_clarification_result(
        _state(response_locale="en-US", clarification_reason=CLARIFICATION_SOURCE_REQUIRED)
    )

    assert rendered is not None
    _update, result = rendered
    assert result.output is not None
    assert "source" in result.output.plain_text()


def test_the_deterministic_writer_renders_the_reason_copy() -> None:
    blocks = writer._clarification_blocks(
        state=_state(clarification_reason=CLARIFICATION_SOURCE_REQUIRED),
        locale="ru-RU",
        user_text="какой срок хранения?",
    )

    assert len(blocks) == 1
    assert "источник" in blocks[0].text  # type: ignore[attr-defined]


def test_the_writer_still_fails_closed_without_question_or_reason() -> None:
    assert writer._clarification_blocks(state=_state(), locale="ru-RU", user_text="") == []
