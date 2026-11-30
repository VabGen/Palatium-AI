# src/palatium_ai/infrastructure/memory/history_fixture.py

"""Операторская фикстура треда: источник для ``--ratify-registry --from-fixtures`` и drill.

Зачем это в ``infrastructure``, а не в тестах. ``--fixture-drill`` — это продовый путь
санации (тот же сервис, та же политика, тот же бэкап), запущенный на сохранённом треде.
Если фикстура живёт только в тесте, drill проверяет копию механики, а не механику. Здесь —
только формат файла и in-memory хранилище; решения об удалении по-прежнему принимает домен.

``is_production = False`` — не флаг настроения: сервис по нему требует состояние
``fixture_verified`` и **не** принимает ``prod_ratified`` от фикстуры. Один и тот же код
не может случайно удалить прод, считая, что проверял фикстуру.
"""

from __future__ import annotations

import asyncio
import hashlib
import json

from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from palatium_ai.domain.memory.ports import ThreadDeletion, ThreadPage
from palatium_ai.domain.memory.turns import DialogRole, DialogTurn


class TurnProvenance(BaseModel):
    """Откуда взята реплика: ``turn_id`` из источника и строка лога/файла.

    Это не «источник вообще», а точная ссылка: без неё фикстура — пересказ, а не доказательство.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    turn_id: str = Field(min_length=1, max_length=128)
    source: str = Field(min_length=1, max_length=500)


class FixtureTurn(BaseModel):
    """Одна реплика фикстуры: текст байт-в-байт как в источнике."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    turn_id: UUID
    seq: int = Field(ge=0)
    role: DialogRole
    content: str = Field(min_length=1, max_length=50_000)
    payload: dict[str, Any] | None = None
    task_id: str | None = None
    provenance: TurnProvenance


class HistoryFixture(BaseModel):
    """Сохранённый тред: реплики + ``sessions.context`` на момент снятия.

    ``session_context`` нужен drill'у: ``TurnState`` живёт там, и проверка «санация не
    потеряла состояние хода» имеет смысл только если состояние в фикстуре есть.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    thread_id: str = Field(min_length=1, max_length=128)
    captured_at: date
    #: Каким образом получены тексты (лог, экспорт, решение владельца).
    provenance: str = Field(min_length=1, max_length=1_000)
    session_context: dict[str, Any] = Field(default_factory=dict)
    turns: tuple[FixtureTurn, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _sequence_is_dense_and_ordered(self) -> HistoryFixture:
        seqs = [turn.seq for turn in self.turns]
        if seqs != list(range(len(seqs))):
            msg = "фикстура: seq реплик обязаны идти 0..n-1 без дырок и перестановок"
            raise ValueError(msg)
        if len({turn.turn_id for turn in self.turns}) != len(self.turns):
            msg = "фикстура: turn_id повторяется"
            raise ValueError(msg)
        return self

    def to_turns(self) -> tuple[DialogTurn, ...]:
        """Доменные реплики в порядке ``seq`` (id фикстуры сохраняются)."""
        return tuple(
            DialogTurn(
                id=turn.turn_id,
                thread_id=self.thread_id,
                role=turn.role,
                content=turn.content,
                payload=dict(turn.payload) if turn.payload is not None else None,
                task_id=turn.task_id,
                seq=turn.seq,
            )
            for turn in self.turns
        )


def load_history_fixture(path: Path) -> HistoryFixture:
    """Прочитать фикстуру. Битый файл — ошибка конфигурации, а не «пустой тред»."""
    raw = path.read_text(encoding="utf-8")
    return HistoryFixture.model_validate_json(raw)


class FixtureHistoryStore:
    """In-memory ``HistorySanitationStore`` для drill'а и golden-теста.

    Удаление меняет только реплики; ``session_context`` копируется в ``ThreadDeletion``
    до и после, поэтому проверка «TurnState не потерян» проходит по тем же полям, что в
    Postgres-адаптере, а не по упрощённой заглушке.
    """

    #: Фикстура — не прод: санация по ней требует ``fixture_verified``, а не ``prod_ratified``.
    is_production = False

    def __init__(self, fixture: HistoryFixture) -> None:
        self._lock = asyncio.Lock()
        self._turns: dict[str, tuple[DialogTurn, ...]] = {fixture.thread_id: fixture.to_turns()}
        self._context: dict[str, dict[str, Any]] = {
            fixture.thread_id: json.loads(json.dumps(fixture.session_context)),
        }

    async def list_thread_ids(self, *, limit: int, cursor: str | None = None) -> ThreadPage:
        ids = tuple(self._turns)
        start = 0 if cursor is None else next((i + 1 for i, tid in enumerate(ids) if tid == cursor), len(ids))
        page = ids[start : start + max(1, limit)]
        has_more = start + len(page) < len(ids)
        return ThreadPage(thread_ids=page, next_cursor=page[-1] if has_more and page else None)

    async def list_turns(self, *, thread_id: str) -> tuple[DialogTurn, ...]:
        return self._turns.get(thread_id, ())

    async def delete_turns(self, *, thread_id: str, turn_ids: Sequence[UUID]) -> ThreadDeletion:
        async with self._lock:
            before = _context_digest(self._context.get(thread_id))
            doomed = set(turn_ids)
            current = self._turns.get(thread_id, ())
            remaining = tuple(turn for turn in current if turn.id not in doomed)
            self._turns[thread_id] = remaining
            after = _context_digest(self._context.get(thread_id))
            return ThreadDeletion(
                thread_id=thread_id,
                deleted_count=len(current) - len(remaining),
                remaining=remaining,
                context_digest_before=before,
                context_digest_after=after,
            )

    async def insert_turns(self, *, thread_id: str, turns: Sequence[DialogTurn]) -> int:
        async with self._lock:
            present = {turn.id for turn in self._turns.get(thread_id, ())}
            added = tuple(turn for turn in turns if turn.id is not None and turn.id not in present)
            merged = tuple(sorted((*self._turns.get(thread_id, ()), *added), key=lambda item: item.seq))
            self._turns[thread_id] = merged
            return len(added)

    async def count_exact_content(self, *, content: str) -> int:
        return sum(1 for turns in self._turns.values() for turn in turns if turn.content == content)

    async def read_session_context(self, *, thread_id: str) -> Mapping[str, Any] | None:
        return self._context.get(thread_id)


def _context_digest(context: Mapping[str, Any] | None) -> str | None:
    if context is None:
        return None
    canonical = json.dumps(context, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


__all__ = [
    "FixtureHistoryStore",
    "FixtureTurn",
    "HistoryFixture",
    "TurnProvenance",
    "load_history_fixture",
]
