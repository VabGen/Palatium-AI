# src/palatium_ai/domain/turn/state.py

"""Состояние хода: единственный владелец «с каким файлом я работаю» (SPEC-002 §4).

Зачем отдельный тип. До этой волны ответ на вопрос «с каким документом мы работаем»
собирался каждый раз заново из окна диалога: активный документ нигде не хранился, а
``resolved_attachments`` пересобирался резолвером на каждом шаге. Отсюда два дефекта из
лога: ``resolve status=ambiguous reason=several_thread_files`` при трёх файлах (ход
заканчивался ничем) и ``attachment_count=0 rehydrate_source=none`` при
``grounding="required"`` (ответ без текста файла).

Состояние — чистые данные: ноль I/O, ноль ссылок на хранилище. Где оно лежит
(Postgres-checkpointer по ADR-0003) решает порт ``domain/ports/turn_state.py`` и сервис,
а не домен. ``version`` — оптимистичная блокировка: два параллельных хода в одном треде
не должны молча затирать ``active_document_id`` друг друга.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from palatium_ai.domain.hitl.file_choice import PendingFileChoice

#: How the assistant addresses the user (T/V distinction), not how ceremonial the prose is
#: (``FormalityLevel`` in ``content_document`` is the document's register). ``unset`` means
#: "the user has not said", and then no instruction reaches the writer: silence, not a guess.
AddressFormality = Literal["unset", "informal", "formal"]


class Requirement(BaseModel):
    """Одно требование пользователя внутри хода («и рекомендации», «тезисно»).

    ``met`` ставит гейт покрытия перед отправкой ответа; потерянное требование —
    это ``partial`` и повторная сборка, а не тихий пропуск (066 п.5).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=2_000)
    source_turn_id: UUID
    met: bool = False


class TurnState(BaseModel):
    """Состояние одного хода. Frozen: обновление — новый экземпляр + новая ``version``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    thread_id: str = Field(min_length=1, max_length=128)
    #: Оптимистичная блокировка: `save(state, expected_version=...)` (SPEC-002 §4).
    version: int = Field(default=0, ge=0)
    #: Документ, вокруг которого идёт работа. ``None`` — файла ещё нет.
    active_document_id: UUID | None = None
    #: Вложения, разрешённые в этом ходе (резолвер, карточка выбора или явный upload).
    resolved_attachments: tuple[UUID, ...] = ()
    requirements: tuple[Requirement, ...] = ()
    #: Открытая HITL-карточка хода (``action_id``); ``None`` — карточки нет.
    pending_hitl: str | None = Field(default=None, min_length=1, max_length=128)
    #: Открытый вопрос «какой из этих файлов?»: имена в порядке карточки. По умолчанию
    #: живёт один следующий ход (B2). Если следующий текст всё ещё про файлы карточки,
    #: expiry-политика может оставить вопрос и перевыпустить карточку (reoffer).
    pending_file_choice: PendingFileChoice | None = None
    locale: str = Field(default="ru-RU", min_length=2, max_length=16)
    #: Версия профиля пользователя, из которой собран блок KNOWN FACTS (SPEC-005).
    facts_version: str | None = Field(default=None, min_length=1, max_length=64)
    #: Версия таблицы политик (``policy.yaml``): ход, начатый на другой версии,
    #: не продолжается молча под новой (SPEC-004).
    policy_version: str = Field(min_length=1, max_length=32)
    revisions_count: int = Field(default=0, ge=0)
    #: The register the writer must keep addressing this user with (C4). Evidence comes from
    #: the user's own words (``AddressFormalityPolicy``), so it outlives one answer: without
    #: a state field the writer re-picked «вы»/«ты» every turn and the chat flipped mid-thread.
    address_formality: AddressFormality = "unset"

    @model_validator(mode="after")
    def _unique(self) -> TurnState:
        """Дубликаты в кортежах — это два мнения об одном: fail-closed на конструкторе."""
        if len(set(self.resolved_attachments)) != len(self.resolved_attachments):
            raise ValueError("resolved_attachments содержит дубликаты")
        requirement_ids = [item.id for item in self.requirements]
        if len(set(requirement_ids)) != len(requirement_ids):
            raise ValueError("requirements содержит дубликаты id")
        if (
            self.active_document_id is not None
            and self.resolved_attachments
            and self.active_document_id not in self.resolved_attachments
        ):
            raise ValueError("active_document_id обязан входить в resolved_attachments")
        return self

    def with_requirements(self, *requirements: Requirement) -> TurnState:
        """Add requirements in order (existing ids win: the first statement is the ask)."""
        seen = {item.id for item in self.requirements}
        added: list[Requirement] = []
        for item in requirements:
            if item.id in seen:
                continue
            seen.add(item.id)
            added.append(item)
        return self.model_copy(update={"requirements": (*self.requirements, *added)})

    def with_active_document(self, attachment_id: UUID) -> TurnState:
        """Point the turn at a document and admit it into the resolved set."""
        resolved = self.resolved_attachments
        if attachment_id not in resolved:
            resolved = (*resolved, attachment_id)
        return self.model_copy(update={"active_document_id": attachment_id, "resolved_attachments": resolved})

    def with_address_formality(self, formality: AddressFormality) -> TurnState:
        """Record how this thread addresses the user; ``unset`` clears the instruction."""
        return self.model_copy(update={"address_formality": formality})


__all__ = ["AddressFormality", "Requirement", "TurnState"]
