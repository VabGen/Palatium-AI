# tests/unit/test_user_speech_window.py

"""Alive continuity: user-speech spine under untrusted prior."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow, user_speech_window


def _turn(role: str, content: str, *, seq: int) -> DialogTurn:
    return DialogTurn(
        id=uuid4(),
        thread_id="t1",
        role=role,  # type: ignore[arg-type]
        content=content,
        seq=seq,
        created_at=datetime.now(UTC),
    )


def test_user_speech_window_drops_assistant_keeps_user() -> None:
    window = DialogTurnWindow(
        thread_id="t1",
        turns=(
            _turn("user", "черновик заявления", seq=0),
            _turn("assistant", "Вот проект…", seq=1),
            _turn("user", "это было в этом диалоге", seq=2),
        ),
    )
    redacted = user_speech_window(window)
    assert redacted is not None
    assert [turn.role for turn in redacted.turns] == ["user", "user"]
    assert redacted.turns[0].content == "черновик заявления"
    assert redacted.turns[1].content == "это было в этом диалоге"


def test_user_speech_window_empty_without_user() -> None:
    window = DialogTurnWindow(
        thread_id="t1",
        turns=(_turn("assistant", "только ответ", seq=0),),
    )
    assert user_speech_window(window) is None
    assert user_speech_window(None) is None
