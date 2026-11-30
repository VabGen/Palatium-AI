"""In-memory dialog turn store behavior used by tests (no Postgres)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from palatium_ai.domain.dialog.history import history_messages, render_history_block
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow


class _FakeDialogTurnStore:
    def __init__(self) -> None:
        self._turns: dict[str, list[DialogTurn]] = {}

    async def append_turn(
        self,
        *,
        thread_id: str,
        role: str,
        content: str,
        task_id: str | None = None,
    ) -> DialogTurn:
        seq = len(self._turns.get(thread_id, []))
        turn = DialogTurn(
            id=uuid4(),
            thread_id=thread_id,
            role=role,  # type: ignore[arg-type]
            content=content,
            task_id=task_id,
            seq=seq,
            created_at=datetime.now(UTC),
        )
        self._turns.setdefault(thread_id, []).append(turn)
        return turn

    async def list_recent_turns(self, *, thread_id: str, limit: int = 12) -> DialogTurnWindow:
        items = self._turns.get(thread_id, [])[-limit:]
        return DialogTurnWindow(thread_id=thread_id, turns=tuple(items), limit=limit)

    async def truncate_keeping(self, *, thread_id: str, keep: int) -> int:
        items = self._turns.get(thread_id, [])
        safe_keep = max(0, keep)
        if safe_keep >= len(items):
            return 0
        deleted = len(items) - safe_keep
        self._turns[thread_id] = items[:safe_keep]
        return deleted


@pytest.mark.asyncio()
async def test_fake_dialog_store_orders_turns() -> None:
    store = _FakeDialogTurnStore()
    await store.append_turn(thread_id="t", role="user", content="a")
    await store.append_turn(thread_id="t", role="assistant", content="b")
    window = await store.list_recent_turns(thread_id="t", limit=10)
    assert [turn.role for turn in window.turns] == ["user", "assistant"]
    assert render_history_block(history_messages(window)).startswith("user:")


def test_history_messages_pin_identity_absent_from_trimmed_window() -> None:
    """Scratchpad / recall hints survive last-K trim as facts, not as user speech (065/I4)."""
    now = datetime.now(UTC)
    # Window holds only recent noise; identity lived in an earlier turn already dropped.
    window = DialogTurnWindow(
        thread_id="t-pin",
        turns=(
            DialogTurn(
                id=uuid4(),
                thread_id="t-pin",
                role="user",
                content="какой сегодня план?",
                seq=10,
                created_at=now,
            ),
            DialogTurn(
                id=uuid4(),
                thread_id="t-pin",
                role="assistant",
                content="сначала разберём задачи",
                seq=11,
                created_at=now,
            ),
        ),
        limit=12,
    )
    messages = history_messages(window, pinned_user_texts=("привет меня зовут геннадий а тебя как?",))

    assert messages[0].role == "system"
    assert messages[0].origin == "memory_facts"
    assert "геннадий" in messages[0].content.casefold()
    # Факт идёт до реплик диалога, а не выдаётся за слова пользователя.
    assert all(message.role != "user" or "геннадий" not in message.content for message in messages[1:])
    assert len(messages) == 3


@pytest.mark.asyncio()
async def test_fake_dialog_store_truncate_keeping_rewinds_edit() -> None:
    store = _FakeDialogTurnStore()
    await store.append_turn(thread_id="t", role="user", content="q1")
    await store.append_turn(thread_id="t", role="assistant", content="a1")
    await store.append_turn(thread_id="t", role="user", content="q2")
    await store.append_turn(thread_id="t", role="assistant", content="a2")
    deleted = await store.truncate_keeping(thread_id="t", keep=2)
    assert deleted == 2
    window = await store.list_recent_turns(thread_id="t", limit=10)
    assert [turn.content for turn in window.turns] == ["q1", "a1"]
    assert await store.truncate_keeping(thread_id="t", keep=2) == 0
    assert await store.truncate_keeping(thread_id="t", keep=0) == 2


def test_history_messages_skips_pin_already_in_window() -> None:
    now = datetime.now(UTC)
    window = DialogTurnWindow(
        thread_id="t-dup",
        turns=(
            DialogTurn(
                id=uuid4(),
                thread_id="t-dup",
                role="user",
                content="меня зовут геннадий",
                seq=0,
                created_at=now,
            ),
        ),
        limit=12,
    )
    messages = history_messages(window, pinned_user_texts=("меня зовут геннадий",))
    assert sum(message.content.count("меня зовут геннадий") for message in messages) == 1
    assert [message.role for message in messages] == ["user"]
