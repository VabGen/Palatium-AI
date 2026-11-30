# tests/golden/test_memory_admission_social_name.py

"""D3 golden: ход, на котором пользователь назвал себя, доходит до записи факта.

Улика 18.11–21.11 (лог, четыре прогона): `memory_extract.skipped`
`reason=task_kind:social_conversation` при `strategy=format_only` — ровно на том ходу,
где прозвучало «меня зовут Геннадий»; то же на `identity_question`
(`memory_lookup`) и `clarification_needed` (`clarify`). Запись не создавалась,
поэтому следующий ход снова спрашивал имя.

Здесь проверяется шов, который виден вниз по потоку: `enqueue_turn_extract` —
единственная дверь в sleep-time extract. Если он не ставит job, факт не записывается
ничем другим.
"""

from __future__ import annotations

import json

from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import pytest

from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.application.services import intent_turn_helpers
from palatium_ai.application.services.intent_turn_helpers import enqueue_turn_extract
from palatium_ai.core.observability.metrics import agent_metrics

_NAME_ASK = "меня зовут геннадий"


class _RecordingConsolidation:
    def __init__(self) -> None:
        self.calls: list[dict[str, str | None]] = []

    async def enqueue(
        self,
        *,
        thread_id: str,
        task_id: str,
        user_id: str | None = None,
        org_id: str | None = None,
    ) -> str:
        self.calls.append({"thread_id": thread_id, "task_id": task_id, "user_id": user_id, "org_id": org_id})
        return "queued"


class _SpyLogger:
    """Записывает события и поля; текст реплик в полях — предмет проверки (I4/020)."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def info(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))

    def warning(self, event: str, **fields: Any) -> None:
        self.events.append((f"WARNING:{event}", fields))

    def debug(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))

    def exception(self, event: str, **fields: Any) -> None:
        self.events.append((f"EXCEPTION:{event}", fields))


def _state(task_kind: str, *, user_text: str | None = None, slot: str | None = None) -> AgentGraphState:
    state: dict[str, Any] = {"routing_intent": SimpleNamespace(task_kind=task_kind)}
    if user_text is not None:
        state["user_text"] = user_text
    if slot is not None:
        state["profile_slot_answer"] = {"slot": slot, "value": "гена"}
    return cast("AgentGraphState", state)


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_name_stated_on_a_social_turn_is_written(monkeypatch: pytest.MonkeyPatch) -> None:
    """«меня зовут геннадий» на social-ходу ⇒ job извлечения поставлен."""
    spy = _SpyLogger()
    monkeypatch.setattr(intent_turn_helpers, "logger", spy)
    consolidation = _RecordingConsolidation()
    task_id = str(uuid4())

    reason = await enqueue_turn_extract(
        consolidation,
        _state("social_conversation", user_text=_NAME_ASK),
        thread_id="th-d3-golden",
        task_id=task_id,
        user_id="user-1",
        org_id=None,
    )

    assert reason == "profile_capture:user.preferred_name"
    assert consolidation.calls == [
        {"thread_id": "th-d3-golden", "task_id": task_id, "user_id": "user-1", "org_id": None},
    ]
    captures = [fields for event, fields in spy.events if event == "memory_extract.profile_capture"]
    assert captures, "допуск виден в логе"
    assert captures[-1]["slot"] == "user.preferred_name"
    assert captures[-1]["task_kind"] == "social_conversation"
    assert _NAME_ASK not in json.dumps(captures[-1], ensure_ascii=False, default=str)


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_durable_fact_without_a_profile_signal_is_written() -> None:
    """Факт без сигнальной фразы («предпочитаю короткие ответы») — тоже факт.

    Улика: оси `social_conversation`/`format_only` отказывали, хотя это ровно то
    предпочтение, которое следующий ход уже не восстановит из контекста. Список
    сигнальных фраз не может быть условием записи — иначе амнезия возвращается.
    """
    consolidation = _RecordingConsolidation()

    reason = await enqueue_turn_extract(
        consolidation,
        _state("social_conversation", user_text="я предпочитаю короткие ответы без вступлений"),
        thread_id="th-d3-fact",
        task_id=str(uuid4()),
        user_id="user-1",
        org_id=None,
    )

    assert reason == "admitted"
    assert len(consolidation.calls) == 1, "ход с фактом ставит extract-job"


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_clarification_answer_with_a_constraint_is_written() -> None:
    """Ответ на уточняющий вопрос несёт ограничение пользователя, а ось — `clarify`."""
    consolidation = _RecordingConsolidation()

    reason = await enqueue_turn_extract(
        consolidation,
        _state("clarification_needed", user_text="считай в евро, курс не пересчитывай"),
        thread_id="th-d3-clarify",
        task_id=str(uuid4()),
        user_id="user-1",
        org_id=None,
    )

    assert reason == "admitted"
    assert len(consolidation.calls) == 1


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_slot_answer_on_an_identity_turn_is_written(monkeypatch: pytest.MonkeyPatch) -> None:
    """«гена» в ответ на наш вопрос — тоже факт, хотя сигнальной фразы нет."""
    spy = _SpyLogger()
    monkeypatch.setattr(intent_turn_helpers, "logger", spy)
    consolidation = _RecordingConsolidation()

    reason = await enqueue_turn_extract(
        consolidation,
        _state("identity_question", user_text="гена", slot="user.preferred_name"),
        thread_id="th-d3-slot",
        task_id=str(uuid4()),
        user_id="user-1",
        org_id=None,
    )

    assert reason == "profile_slot:user.preferred_name"
    assert len(consolidation.calls) == 1
    slots = [fields for event, fields in spy.events if event == "memory_extract.profile_slot_answer"]
    assert slots
    assert slots[-1]["slot"] == "user.preferred_name"


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_turn_without_user_words_is_the_explicit_denial(monkeypatch: pytest.MonkeyPatch) -> None:
    """Отказ остаётся, но по явной причине: слов пользователя нет — факта быть не могло."""
    spy = _SpyLogger()
    monkeypatch.setattr(intent_turn_helpers, "logger", spy)
    consolidation = _RecordingConsolidation()
    before = agent_metrics.memory_extract_skipped_count("no_user_text")

    reason = await enqueue_turn_extract(
        consolidation,
        _state("clarification_needed"),
        thread_id="th-d3-empty",
        task_id=str(uuid4()),
        user_id="user-1",
        org_id=None,
    )

    assert reason == "no_user_text"
    assert consolidation.calls == []
    assert agent_metrics.memory_extract_skipped_count("no_user_text") == before + 1
    skipped = [fields for event, fields in spy.events if event == "memory_extract.skipped"]
    assert skipped
    assert skipped[-1]["reason"] == "no_user_text"
