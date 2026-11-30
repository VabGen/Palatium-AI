"""Unit tests for Contextualizer / dialog prompt budgets (SPEC-003: whole turns, no mid-cut)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from palatium_ai.domain.dialog.history import (
    history_messages,
    limit_history_messages,
    render_history_block,
)
from palatium_ai.domain.memory.budget import clip_memory_hints
from palatium_ai.domain.memory.recall import MemoryHit, MemoryRecallBundle
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow


def test_dialog_window_total_char_budget() -> None:
    turns = tuple(
        DialogTurn(
            id=uuid4(),
            thread_id="th",
            role="assistant",
            content="x" * 900,
            seq=idx,
            created_at=datetime.now(UTC),
        )
        for idx in range(5)
    )
    window = DialogTurnWindow(thread_id="th", turns=turns)
    block = render_history_block(history_messages(window), max_chars=1500)
    assert len(block) <= 1500
    # Обрезки посреди реплики нет: блок — целые строки по 900 символов.
    assert "…" not in block
    assert block.count("assistant: ") == 1


def test_oversized_turn_is_dropped_not_cut() -> None:
    """I5: реплика входит целиком или не входит вовсе — половина фразы не выдаётся."""
    now = datetime.now(UTC)
    window = DialogTurnWindow(
        thread_id="th",
        turns=(
            DialogTurn(
                id=uuid4(),
                thread_id="th",
                role="user",
                content="U" * 5_000,
                seq=0,
                created_at=now,
            ),
            DialogTurn(
                id=uuid4(),
                thread_id="th",
                role="assistant",
                content="A" * 5_000,
                seq=1,
                created_at=now,
            ),
        ),
    )
    messages = history_messages(window)
    # Оба хода целиком, без усечения: 10 000 символов текста + служебные префиксы.
    assert messages[0].content == "U" * 5_000
    assert messages[1].content == "A" * 5_000
    assert all(not message.content.endswith("…") for message in messages)

    # Бюджет 6 000: новейший assistant (5 013) помещается, старый user — нет.
    kept = limit_history_messages(messages, max_chars=6_000)
    assert [message.role for message in kept] == ["assistant"]
    assert kept[0].content == "A" * 5_000

    # Бюджет меньше новейшей реплики: история пуста, а не «половина утверждения».
    assert limit_history_messages(messages, max_chars=100) == ()
    note = render_history_block(messages, max_chars=100)
    assert "не помещается в лимит целиком" in note
    assert "A" not in note


def test_clip_memory_hints_empty() -> None:
    assert clip_memory_hints(()) == ()


def test_hint_texts_respect_max_chars() -> None:
    hits = (
        MemoryHit(text="a" * 200, kind="fact", confidence=0.9, score=2),
        MemoryHit(text="b" * 200, kind="fact", confidence=0.9, score=1),
    )
    bundle = MemoryRecallBundle(thread_id="t", hits=hits, max_items=4, max_chars=220)
    assert len(bundle.hint_texts) == 1
    assert len(bundle.hint_texts[0]) <= 220
