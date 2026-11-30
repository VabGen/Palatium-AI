# tests/unit/test_harness_dialog_flatten.py

"""Сводка диалога для компакции не содержит протокола и не режет ходы (I4/I5).

``_flatten_dialog_window_json`` — вход ``ContextBuilder.compact``: если сюда проходит
``<<<…>>>``, суммаризатор пересказывает служебный протокол как речь пользователя, и мусор
возвращается в промпт уже в виде «факта».
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from palatium_ai.application.agents.harness import _flatten_dialog_window_json
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow


def _window(*turns: DialogTurn) -> DialogTurnWindow:
    return DialogTurnWindow(thread_id="th-harness", turns=turns, limit=12)


def _turn(role: str, content: str, *, seq: int) -> DialogTurn:
    return DialogTurn(
        id=uuid4(),
        thread_id="th-harness",
        role=role,  # type: ignore[arg-type]
        content=content,
        seq=seq,
        created_at=datetime.now(UTC),
    )


def test_flatten_drops_protocol_turns() -> None:
    window = _window(
        _turn("user", "разбери заявку", seq=0),
        _turn("user", "<<<UNTRUSTED_HITL_LABEL kind=confirm>>>", seq=1),
        _turn("assistant", "разбираю", seq=2),
    )
    flat = _flatten_dialog_window_json(window.model_dump_json())

    assert flat == "user: разбери заявку\nassistant: разбираю"
    assert "<<<" not in flat


def test_flatten_keeps_long_turn_whole() -> None:
    long_turn = "а" * 9_000
    flat = _flatten_dialog_window_json(_window(_turn("user", long_turn, seq=0)).model_dump_json())

    assert flat.endswith("а" * 9_000)
    assert "…" not in flat


def test_flatten_of_empty_window_is_empty_string() -> None:
    assert _flatten_dialog_window_json(_window().model_dump_json()) == ""


def test_malformed_window_does_not_brick_the_turn() -> None:
    assert _flatten_dialog_window_json("{not json") == ""
