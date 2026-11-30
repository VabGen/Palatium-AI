"""I5 — the dialog is a list of whole messages; nothing is cut in the middle of one.

Spec: ``docs/specs/SPEC-003.md`` §4 (``clear_tool_results``).

The production defect: assistant turns were clipped at 1201 characters plus "…", and history
was trimmed by characters instead of messages. Trimming is allowed only by *replacing* a
message (compaction, tool-result clearing) — never by shortening the text of a message.
"""

from __future__ import annotations

from typing import Any

from tests.support.invariants import require_module

_SPEC = "SPEC-003 §4"
_BUILDER = "palatium_ai.application.services.context_builder"
_MESSAGES = "palatium_ai.domain.dialog.messages"


def _builder() -> Any:
    return require_module(_BUILDER, symbol="clear_tool_results", spec=_SPEC)


def _messages() -> Any:
    return require_module(_MESSAGES, symbol="Message", spec=_SPEC)


def _history() -> list[Any]:
    message = _messages().Message
    long_tool_body = "ALPHA " * 400
    return [
        message(role="user", content="первый вопрос", origin="user_typed"),
        message(role="assistant", content="длинный ответ на первый вопрос", origin="history"),
        message(role="tool", content=long_tool_body, origin="tool_result", tool_call_id="call_1"),
    ]


def test_clearing_tool_results_keeps_messages_whole() -> None:
    history = _history()
    cleared = _builder().clear_tool_results(history, keep_last=0)

    assert len(cleared) == len(history), "I5: clearing must replace messages, not delete half of one"
    assert cleared[0].content == history[0].content
    assert cleared[1].content == history[1].content
    assert cleared[2].tool_call_id == "call_1", "I5: the call id survives the placeholder"
    assert cleared[2].content != history[2].content
    assert cleared[2].content.startswith("[прочитано:"), (
        "I5: an old tool result is replaced by a documented placeholder, never truncated"
    )


def test_kept_tool_results_are_untouched() -> None:
    history = _history()
    kept = _builder().clear_tool_results(history, keep_last=1)
    assert kept[2].content == history[2].content


def test_assembled_turn_drops_whole_turns_never_halves_of_one() -> None:
    """Сборка хода соблюдает тот же запрет: переполнение → нет целого хода, не полфразы."""
    build_messages = _builder().build_messages
    message = _messages().Message
    turn_state = require_module("palatium_ai.domain.turn.state", symbol="TurnState", spec=_SPEC).TurnState
    state = turn_state(thread_id="th-invariant", policy_version="policy-v1", locale="ru-RU")

    long_turn = "требование " * 400
    assembly = build_messages(
        persona=message(role="system", origin="persona", content="Ты ассистент."),
        state=state,
        history=(
            message(role="user", content=long_turn, origin="user_typed"),
            message(role="assistant", content="ответ на требование", origin="history"),
        ),
        user_text="и ещё тезисно",
        token_budget=120,
    )

    contents = [item.content for item in assembly.messages]
    assert assembly.tokens_used <= assembly.token_budget
    assert long_turn not in contents
    assert all("…" not in content for content in contents)
    assert contents[-1] == "и ещё тезисно"
    assert any(content == "ответ на требование" for content in contents)
