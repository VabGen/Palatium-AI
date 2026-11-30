# src/palatium_ai/domain/ports/turn_state.py

"""Хранилище состояния хода (SPEC-002 §4).

Порт, а не решение о хранилище: по ADR-0003 short-term SoT — Postgres-checkpointer
(``AgentState``), и вторая таблица «всего состояния» запрещена (050). Адаптер к
чекпоинтеру живёт в infrastructure; домен и сервис знают только этот протокол.

``save`` обязан проверять ``expected_version`` и падать, а не перезаписывать: два
параллельных хода в одном треде иначе молча разойдутся по ``active_document_id``.
"""

from __future__ import annotations

from typing import Protocol

from palatium_ai.domain.sessions.models import SessionRecord
from palatium_ai.domain.turn.state import TurnState


class TurnStateVersionConflictError(RuntimeError):
    """The stored version is not ``expected_version`` — the caller must reload, not retry blind."""


class TurnStateRepo(Protocol):
    """Owner-scoped load/save with optimistic concurrency (SPEC-002 §4)."""

    async def load(self, thread_id: str) -> TurnState:
        """Return the stored state, or a fresh ``version=0`` state for an unknown thread."""
        ...

    async def save(self, state: TurnState, *, expected_version: int) -> TurnState:
        """Persist ``state`` when the stored version is ``expected_version``; return stored state.

        Raises:
        ------
        TurnStateVersionConflictError
            The row moved (another turn saved first). Never silently overwrite.

        """
        ...


class TurnStateSessionPort(Protocol):
    """Minimal surface of the thread row owner that the ``turn_state`` projection needs.

    Not ``SessionStore``: the projection reads one row and merges one context patch.
    Requiring the full store (listing, renames, lifecycle) from every caller — including
    the fakes that only implement ``get_session``/``touch_session`` — would be a fake
    contract for features this adapter never uses.
    """

    async def get_by_thread_id(self, *, thread_id: str) -> SessionRecord | None:
        """Read the thread's row (``None`` for an unknown thread)."""
        ...

    async def touch_session(
        self,
        *,
        thread_id: str,
        user_id: str | None = None,
        title: str | None = None,
        context_patch: dict[str, object] | None = None,
        status: str = "active",
        expected_turn_state_version: int | None = None,
    ) -> SessionRecord:
        """Merge ``context_patch`` into the thread's row.

        ``expected_turn_state_version`` — R1: адаптер обязан сравнить версию ``turn_state``
        **внутри** транзакции, держащей advisory-замок треда, и поднять
        ``TurnStateVersionConflictError``, если она не равна ожидаемой. Проверка снаружи
        (перед вызовом) — лишь ранний отказ, доказательством она не является.
        """
        ...


#: Контракт R1: compare-and-swap версии ``TurnState`` выполняется под тем же транзакционным
#: advisory-замком треда, что и запись реплик. Значение читает ``--apply`` санации: пока оно
#: ``False``, удаление реплик на треде запрещено — иначе можно потерять ``TurnState``.
#: Доказательство — ``tests/integration/test_turn_state_cas_concurrency.py``.
TURN_STATE_CAS_UNDER_THREAD_LOCK = True


__all__ = [
    "TURN_STATE_CAS_UNDER_THREAD_LOCK",
    "TurnStateRepo",
    "TurnStateSessionPort",
    "TurnStateVersionConflictError",
]
