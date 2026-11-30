# src/palatium_ai/application/services/turn_state_service.py

"""Загрузка/запись состояния хода (SPEC-002 §5, 066 п.1).

Одно правило, ради которого сервис существует: состояние читается **в начале** хода и
пишется **один раз в конце**, атомарно, с ожидаемой версией. Резолвер вложения вызывается
один раз в начале хода, и его результат попадает в состояние, а не пересобирается на
каждом шаге («attachment_count=0» при трёх файлах — ровно след пересборки).

Сервис не решает, где лежит состояние: это делает адаптер ``TurnStateRepo`` (ADR-0003 —
Postgres-checkpointer). Здесь нет ни SQL, ни кэша, ни ретраев на конфликт версий: конфликт
означает, что ход параллельно изменили, и слепой повтор затрёт чужой ``active_document_id``.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from palatium_ai.core.logging import get_logger
from palatium_ai.domain.policies.address_formality import AddressFormalityPolicy
from palatium_ai.domain.policies.file_reference import FileReferencePolicy, FileReferenceResolution
from palatium_ai.domain.ports.turn_state import TurnStateRepo
from palatium_ai.domain.turn.state import Requirement, TurnState

logger = get_logger(__name__)


class ResolvedTurnDocuments(BaseModel):
    """Результат разрешения вложений за ход — вход для ``apply_resolution``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    resolved: tuple[UUID, ...] = ()
    active_document_id: UUID | None = None


def resolution_to_documents(
    resolution: FileReferenceResolution | None,
    *,
    explicit_ids: Sequence[UUID] = (),
    previous: TurnState | None = None,
) -> ResolvedTurnDocuments:
    """Единственное отображение исхода резолвера в документы хода (SPEC-002 §5).

    Правила (структурные, без догадок):

    * явные вложения этого хода — всегда документы хода; один файл становится активным,
      два и более — нет (выбор за пользователем, не за кодом);
    * резолвер добавляет файл только по **именованному** свидетельству
      (``is_named_reference``) или явному «все файлы» (``all_requested``):
      ``single_thread_file`` — удобство политики для треда из одного файла, а не
      подтверждение, что произвольный вопрос про этот файл (055: шутка после webp);
    * нет свидетельства — состояние не переписывается: вопрос без нового указания на файл
      продолжает документ, с которым тред уже работал (SPEC-002 §7, «продолжение без
      упоминания»);
    * ``ambiguous``/``no_match`` не выбирают файл вовсе: карточку выбора выпускает HITL-флоу,
      и до её закрытия активного документа у хода нет.
    """
    resolved = tuple(dict.fromkeys(explicit_ids))
    active = resolved[0] if len(resolved) == 1 else None
    named = _named_documents(resolution)
    if named is not None:
        ids, named_active = named
        resolved = tuple(dict.fromkeys((*resolved, *ids)))
        active = named_active or active
    if not resolved:
        return ResolvedTurnDocuments(
            resolved=previous.resolved_attachments if previous is not None else (),
            active_document_id=previous.active_document_id if previous is not None else None,
        )
    if active is None and previous is not None and previous.active_document_id in resolved:
        # Тот же документ остаётся активным, пока он входит в набор хода.
        active = previous.active_document_id
    return ResolvedTurnDocuments(resolved=resolved, active_document_id=active)


def _named_documents(
    resolution: FileReferenceResolution | None,
) -> tuple[tuple[UUID, ...], UUID | None] | None:
    """Ids + active id when the resolver resolved on *named* evidence (``None`` otherwise)."""
    if resolution is None or resolution.status != "resolved":
        return None
    if not (FileReferencePolicy.is_named_reference(resolution) or resolution.reason == "all_requested"):
        return None
    ids = resolution.attachment_ids
    if not ids and resolution.attachment_id is not None:
        ids = (resolution.attachment_id,)
    return tuple(ids), resolution.attachment_id


class TurnStateService:
    """Read at turn start, write once at turn end (optimistic version check)."""

    def __init__(self, *, repo: TurnStateRepo, policy_version: str) -> None:
        if not policy_version.strip():
            msg = "policy_version is required: a turn must know which policy table it runs under"
            raise ValueError(msg)
        self._repo = repo
        self._policy_version = policy_version.strip()

    async def begin(self, thread_id: str, *, locale: str | None = None) -> TurnState:
        """Load the thread's state; an unknown thread yields a fresh ``version=0`` state."""
        state = await self._repo.load(thread_id)
        updates: dict[str, object] = {}
        if state.policy_version != self._policy_version:
            # A turn started under an older table is a different turn: reset the
            # per-turn counters instead of carrying a half-applied policy forward.
            updates["policy_version"] = self._policy_version
            updates["revisions_count"] = 0
        if locale and locale != state.locale:
            updates["locale"] = locale
        if updates:
            state = state.model_copy(update=updates)
        return state

    @staticmethod
    def apply_resolution(state: TurnState, resolution: ResolvedTurnDocuments) -> TurnState:
        """Store what the resolver decided — once per turn, never recomputed per step (I6)."""
        resolved = resolution.resolved
        active = resolution.active_document_id
        if active is not None and active not in resolved:
            resolved = (*resolved, active)
        if active is None and state.active_document_id is not None and state.active_document_id in resolved:
            # A follow-up with no new mention keeps the document it was working on.
            active = state.active_document_id
        return state.model_copy(update={"resolved_attachments": resolved, "active_document_id": active})

    @staticmethod
    def apply_address_formality(state: TurnState, user_text: str) -> TurnState:
        """Store the register the user's own words prove (C4); no evidence keeps the current one.

        The writer used to pick «вы»/«ты» from scratch every turn, so one thread could flip
        forms between answers. Evidence is the user's pronouns only; ambiguity leaves the
        stored register untouched instead of guessing (see ``AddressFormalityPolicy``).
        """
        detected = AddressFormalityPolicy.detect(user_text)
        if detected is None:
            return state
        return state.with_address_formality(detected)

    @staticmethod
    def apply_requirements(state: TurnState, requirements: Sequence[Requirement]) -> TurnState:
        """Accumulate requirements within the turn (066 п.5); re-statements do not duplicate."""
        return state.with_requirements(*requirements)

    async def commit(self, state: TurnState) -> TurnState:
        """Persist once at the end of the turn; a version conflict is surfaced, not retried."""
        saved = await self._repo.save(state, expected_version=state.version)
        logger.info(
            "turn_state.saved",
            thread_id=state.thread_id,
            version=saved.version,
            # Counts and ids only: the document's content never enters a log line (020).
            active_document_id=str(saved.active_document_id) if saved.active_document_id else "",
            requirement_count=len(saved.requirements),
            resolved_count=len(saved.resolved_attachments),
        )
        return saved


__all__ = ["ResolvedTurnDocuments", "TurnStateService", "resolution_to_documents"]
