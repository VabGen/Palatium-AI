# tests/unit/test_thread_messages_snapshot.py

"""Снимок ``messages[]`` канарейки: реплики идут тем же путём, что в промпт (I4/I5).

Почему отдельный тест. Отчёт санации намеренно без текста, а канарейку принимает человек:
ему показывают итоговый диалог. Если снимок собирать «своим» кодом, он может показать
красивый JSON при сломанном треде. Здесь снимок обязан совпадать с ``history_messages``:
маркер не становится сообщением, пустая реплика не изобретается, порядок сохраняется.
"""

from __future__ import annotations

import importlib.util

from datetime import UTC, datetime
from types import ModuleType
from uuid import UUID

import pytest

from palatium_ai.domain.memory.turns import DialogRole, DialogTurn
from tests.support.invariants import REPO_ROOT

_SCRIPT = REPO_ROOT / "scripts" / "thread_messages.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("thread_messages", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def snapshot_module() -> ModuleType:
    return _load()


def _turn(seq: int, role: DialogRole, content: str) -> DialogTurn:
    return DialogTurn(
        id=UUID(int=seq + 1),
        thread_id="thread-canary",
        role=role,
        content=content,
        seq=seq,
        created_at=datetime(2026, 11, 20, tzinfo=UTC),
    )


def test_snapshot_keeps_real_turns_in_order(snapshot_module: ModuleType) -> None:
    turns = (
        _turn(0, "user", "меня зовут геннадий"),
        _turn(1, "assistant", "Приятно познакомиться, Геннадий."),
        _turn(2, "user", "сделай разбор файла"),
    )

    payload = snapshot_module.snapshot_messages("thread-canary", turns)

    assert payload["turns"] == 3
    assert [message["content"] for message in payload["messages"]] == [
        "меня зовут геннадий",
        "Приятно познакомиться, Геннадий.",
        "сделай разбор файла",
    ]
    assert [message["role"] for message in payload["messages"]] == ["user", "assistant", "user"]
    assert payload["dropped_turns"] == 0
    assert payload["protocol_marker_turns"] == []


def test_protocol_marker_row_is_not_a_message_and_is_reported(snapshot_module: ModuleType) -> None:
    marker = "<<<HITL_CHOICE_RESUME kind=clarify action_id=choice_1>>>"
    turns = (_turn(0, "user", "привет"), _turn(1, "assistant", marker))

    payload = snapshot_module.snapshot_messages("thread-canary", turns)

    assert [message["content"] for message in payload["messages"]] == ["привет"]
    assert payload["dropped_turns"] == 1
    assert payload["protocol_marker_turns"] == [1]


def test_empty_turn_is_dropped_not_rendered_as_blank(snapshot_module: ModuleType) -> None:
    turns = (_turn(0, "user", "привет"), _turn(1, "assistant", "   "))

    payload = snapshot_module.snapshot_messages("thread-canary", turns)

    assert len(payload["messages"]) == 1
    assert payload["dropped_turns"] == 1


def test_snapshot_of_an_empty_thread_is_empty_not_an_error(snapshot_module: ModuleType) -> None:
    payload = snapshot_module.snapshot_messages("thread-canary", ())

    assert payload["messages"] == []
    assert payload["turns"] == 0
    assert payload["dropped_turns"] == 0
