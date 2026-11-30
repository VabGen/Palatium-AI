# src/palatium_ai/domain/policies/sanitation_candidates.py

"""Обнаружение непокрытых инородных реплик — **только для отчёта** (SPEC-003 §11 Q1).

Зачем отдельный модуль. Реестр санации удаляет только точные строки, и это правильно: удаление
по эвристике стёрло бы слова пользователя. Но тогда любая инородная строка, которой ещё нет в
реестре, остаётся незамеченной. ``--report-candidates`` закрывает этот пробел: он **находит**
подозрительные реплики структурными сигнатурами и показывает их оператору, а удаляет их
по-прежнему только реестр. Эвристика разрешена для обнаружения и запрещена для удаления —
это разные операции с разными последствиями.

Классификация устроена как факты о форме текста, а не как оценка качества ответа:

* ``profile_fact_as_reply`` — реплика **пользователя** начинается с ``User prefers``: так
  выглядит факт профиля, записанный как реплика (I4/I8). Это не оценка содержания.
* ``code_fixture`` — реплика пользователя содержит код-фикстуру (`````python``, ``def …``,
  ``<html``): тестовый промпт, а не вопрос по документу. Ответы ассистента с кодом сюда не
  попадают: плохой/хороший ответ модели — не инородный объект.
* ``multi_task_paste`` — реплика пользователя содержит три и более нумерованных задания:
  форма фикстуры «выполни три задачи».
* ``flattened_transcript`` — в тексте есть строки ``user:``/``assistant:``: склейка истории
  в одну реплику (дефект I4), а не речь человека.
* ``test_prompt_phrase`` — реплика пользователя содержит фразу-маркер тестового промпта из
  evidence SPEC-003 («рынок электромобилей», «ТехноСфера», «напиши функцию на Python»).

Ни одна сигнатура не возвращает вердикт «удалить». Её результат — ``CandidateKind`` и
причина, по которой оператор должен посмотреть на строку.
"""

from __future__ import annotations

import re

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from palatium_ai.domain.memory.turns import DialogTurn
from palatium_ai.domain.policies.history_sanitation import (
    SERVICE_MARKER,
    SanitationRegistry,
    sha256_text,
)

CandidateKind = Literal[
    "profile_fact_as_reply",
    "code_fixture",
    "multi_task_paste",
    "flattened_transcript",
    "test_prompt_phrase",
]

#: Порядок фиксирован: отчёт печатает группы в этом порядке, а не в порядке обхода БД.
CANDIDATE_KINDS: tuple[CandidateKind, ...] = (
    "profile_fact_as_reply",
    "code_fixture",
    "multi_task_paste",
    "flattened_transcript",
    "test_prompt_phrase",
)

_PROFILE_FACT = re.compile(r"^\s*User\s+prefers\b", re.IGNORECASE)
_CODE_FIXTURE = re.compile(r"(```python\b|^\s*def\s+\w+\s*\(|<!DOCTYPE\s+html|<html\b)", re.IGNORECASE | re.MULTILINE)
_NUMBERED_TASK = re.compile(r"^\s*\d+[.)]\s+\S", re.MULTILINE)
_FLATTENED = re.compile(r"(^|\n)\s*(user|assistant|system)\s*:\s+\S")
_TEST_PHRASES: tuple[str, ...] = (
    "рынок электромобилей",
    "техносфера",
    "напиши функцию на python",
)

#: Короткий фрагмент для отчёта: оператор узнаёт строку, не читая весь транскрипт.
_PREVIEW_CHARS = 160
#: Сколько разных thread id печатать на группу: остальные — счётчиком.
_MAX_THREADS_PER_GROUP = 20
#: Сколько уникальных образцов текста печатать на группу.
_MAX_SAMPLES_PER_GROUP = 5


class CandidateHit(BaseModel):
    """Одна подозрительная реплика: сигнатура + измерения + фрагмент для оператора."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: CandidateKind
    thread_id: str
    seq: int = Field(ge=0)
    role: str
    chars: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    #: Первые ``_PREVIEW_CHARS`` символов. Только для консоли оператора, не для логов.
    preview: str

    @classmethod
    def of(cls, kind: CandidateKind, turn: DialogTurn) -> CandidateHit:
        return cls(
            kind=kind,
            thread_id=turn.thread_id,
            seq=turn.seq,
            role=turn.role,
            chars=len(turn.content),
            sha256=sha256_text(turn.content),
            preview=turn.content[:_PREVIEW_CHARS],
        )


class CandidateGroup(BaseModel):
    """Группа одинаковых по сигнатуре находок (не по тексту: тексты разные)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: CandidateKind
    count: int = Field(ge=0)
    thread_ids: tuple[str, ...]
    thread_count: int = Field(ge=0)
    samples: tuple[CandidateHit, ...]


class CandidateReport(BaseModel):
    """Результат ``--report-candidates``: только чтение, ноль удалений."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    threads_seen: int = Field(ge=0)
    turns_seen: int = Field(ge=0)
    groups: tuple[CandidateGroup, ...] = ()
    #: Скан упёрся в лимит: за границей могли остаться находки.
    truncated: bool = False
    #: С какого курсора продолжить (``--resume-cursor``). ``None`` — скан полон.
    next_cursor: str | None = None

    @property
    def total(self) -> int:
        return sum(group.count for group in self.groups)


def classify(turn: DialogTurn, registry: SanitationRegistry) -> CandidateKind | None:
    """Сигнатура подозрительной реплики или ``None``.

    Покрытое реестром и служебные маркеры не считаются кандидатами: у них уже есть вердикт.
    Ответы ассистента проверяются только на склейку истории: остальное — его текст.
    """
    content = turn.content
    if SERVICE_MARKER in content or registry.match(content) is not None:
        return None
    if turn.role == "assistant":
        return "flattened_transcript" if _FLATTENED.search(content) else None
    if _PROFILE_FACT.search(content):
        return "profile_fact_as_reply"
    if _CODE_FIXTURE.search(content):
        return "code_fixture"
    if len(_NUMBERED_TASK.findall(content)) >= 3:
        return "multi_task_paste"
    if _FLATTENED.search(content):
        return "flattened_transcript"
    folded = content.casefold()
    if any(phrase in folded for phrase in _TEST_PHRASES):
        return "test_prompt_phrase"
    return None


def build_report(
    hits: list[CandidateHit],
    *,
    threads_seen: int,
    turns_seen: int,
    truncated: bool,
    next_cursor: str | None = None,
) -> CandidateReport:
    """Сгруппировать находки по сигнатуре, сохранив детерминированный порядок."""
    groups: list[CandidateGroup] = []
    for kind in CANDIDATE_KINDS:
        matched = [hit for hit in hits if hit.kind == kind]
        if not matched:
            continue
        thread_ids = tuple(dict.fromkeys(hit.thread_id for hit in matched))
        samples: list[CandidateHit] = []
        seen_hashes: set[str] = set()
        for hit in matched:
            if hit.sha256 in seen_hashes:
                continue
            seen_hashes.add(hit.sha256)
            samples.append(hit)
            if len(samples) >= _MAX_SAMPLES_PER_GROUP:
                break
        groups.append(
            CandidateGroup(
                kind=kind,
                count=len(matched),
                thread_ids=thread_ids[:_MAX_THREADS_PER_GROUP],
                thread_count=len(thread_ids),
                samples=tuple(samples),
            )
        )
    return CandidateReport(
        threads_seen=threads_seen,
        turns_seen=turns_seen,
        groups=tuple(groups),
        truncated=truncated,
        next_cursor=next_cursor,
    )


__all__ = [
    "CANDIDATE_KINDS",
    "CandidateGroup",
    "CandidateHit",
    "CandidateKind",
    "CandidateReport",
    "build_report",
    "classify",
]
