# src/palatium_ai/domain/memory/ports.py

"""Порты памяти (DIP): transcript store + cross-thread memory."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from palatium_ai.domain.memory.replay import ReplayPlan
from palatium_ai.domain.memory.turns import DialogRole, DialogTurn, DialogTurnWindow


@dataclass(frozen=True, slots=True)
class ThreadPage:
    """Страница тредов для полного скана (SPEC-003 §11 Q1, пагинация).

    ``next_cursor`` — ``None``, когда страница последняя. Курсор непрозрачен для вызывающего:
    его формат (``last_activity|thread_id``) знает только адаптер, иначе порядок скана
    становится частью домена.
    """

    thread_ids: tuple[str, ...]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class ThreadDeletion:
    """Результат адресного удаления: точный счёт и оставшиеся реплики.

    ``remaining`` читается в **той же транзакции** под блокировкой треда, поэтому снимок
    «после» не разъезжается с удалением. Проверка I4/I5 идёт по нему, а не по второму
    запросу, который мог бы увидеть чужую запись и превратиться в ложный откат.

    ``context_digest_before``/``context_digest_after`` — хеш ``sessions.context`` (там живёт
    ``TurnState``), прочитанный **в той же транзакции** до и после ``DELETE``. Равные значения
    — доказательство, что удаление реплик не задело состояние хода; разные — повод откатить,
    потому что санация не имеет права терять ``TurnState``.
    """

    thread_id: str
    deleted_count: int
    remaining: tuple[DialogTurn, ...]
    context_digest_before: str | None = None
    context_digest_after: str | None = None

    @property
    def preserves_context(self) -> bool:
        """Удаление не изменило ``sessions.context`` (включая случай «сессии нет»)."""
        return self.context_digest_before == self.context_digest_after


class DialogTurnStore(Protocol):
    """Persist / load dialog transcript (ordered turns)."""

    async def append_turn(
        self,
        *,
        thread_id: str,
        role: DialogRole,
        content: str,
        task_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> DialogTurn:
        """Append one turn; returns persisted turn with seq."""
        ...

    async def list_recent_turns(self, *, thread_id: str, limit: int = 12) -> DialogTurnWindow:
        """Load last-K turns for a thread (oldest → newest)."""
        ...

    async def truncate_keeping(self, *, thread_id: str, keep: int) -> int:
        """Keep the first ``keep`` turns (by seq); delete the rest. Returns deleted count.

        ``keep=0`` clears the transcript. Used by user Edit (Big Tech rewind).
        """
        ...

    async def claim_turn_replay(
        self,
        *,
        thread_id: str,
        task_id: str,
        content: str,
        payload: dict[str, Any] | None = None,
    ) -> ReplayPlan:
        """Atomically decide and apply a repeated turn id (owner step 1.8).

        One transaction under the thread lock: read the tail, plan with
        ``domain.memory.replay.plan_turn_replay``, delete exactly the failed pair by id and
        append the retry's user turn when the plan says so. A duplicate retry (another tab
        already claimed the id) writes nothing. Returns the plan that was executed.
        """
        ...


class HistorySanitationStore(Protocol):
    """Хранилище для одноразовой санации транскрипта (SPEC-003 §11 Q1).

    Отдельный порт, а не методы ``DialogTurnStore``: это операция над продовыми данными,
    которую запускает скрипт, и рантайм-пути она не нужна. Держать её отдельно — значит не
    расширять контракт живого чтения/записи историей, которая удаляется один раз.

    ``is_production`` — не украшение: сервис по нему выбирает, какое состояние реестра
    открывает ``--apply`` (``prod_ratified``) и какое — нет (``fixture_verified``). Фикстура
    не может объявить себя продом, не соврав в одном месте.
    """

    is_production: bool

    async def list_thread_ids(self, *, limit: int, cursor: str | None = None) -> ThreadPage:
        """Страница тредов с репликами (последние активные первыми), keyset-курсор.

        ``cursor`` — ``next_cursor`` предыдущей страницы. Курсор, а не ``OFFSET``: при
        параллельной активности ``OFFSET`` пропускает или дублирует треды, а скан,
        который «не видел» грязный тред, не имеет права называться полным.
        """
        ...

    async def list_turns(self, *, thread_id: str) -> tuple[DialogTurn, ...]:
        """Все реплики треда по возрастанию ``seq`` — санация не ограничена окном."""
        ...

    async def delete_turns(self, *, thread_id: str, turn_ids: Sequence[UUID]) -> ThreadDeletion:
        """Удалить ровно эти реплики под блокировкой треда; вернуть счёт и остаток."""
        ...

    async def insert_turns(self, *, thread_id: str, turns: Sequence[DialogTurn]) -> int:
        """Вернуть удалённые реплики (restore-drill и авто-откат), идемпотентно по id.

        Существующая строка с тем же id не перезаписывается: восстановление не должно
        менять реплику, которую кто-то успел дописать. Возвращает число вставленных строк.
        """
        ...

    async def count_exact_content(self, *, content: str) -> int:
        """Сколько реплик во всей базе дословно равны строке (ратификация реестра).

        Это доказательство факта, а не поиск: реестр утверждает «такая строка была в проде»,
        и ратификация обязана подтвердить её наличием, а не совпадением с собственной копией.
        """
        ...

    async def read_session_context(self, *, thread_id: str) -> Mapping[str, object] | None:
        """``sessions.context`` треда (там ``TurnState``) или ``None``, если строки нет.

        Нужно предусловию ``--apply``: санация не имеет права удалить реплику, на которую
        ссылается ``TurnState.requirements[].source_turn_id``. Читает адаптер, решает сервис.
        """
        ...


class MemoryPort(Protocol):
    """Cross-thread long-term memory (user/org namespaces). Sleep-time writes here."""

    async def put(
        self,
        *,
        namespace: tuple[str, ...],
        key: str,
        value: dict[str, object],
    ) -> None:
        """Upsert a memory item under namespace/key."""
        ...

    async def get(self, *, namespace: tuple[str, ...], key: str) -> dict[str, object] | None:
        """Fetch one item or None."""
        ...

    async def search(
        self,
        *,
        namespace: tuple[str, ...],
        query: str,
        limit: int = 8,
    ) -> list[dict[str, object]]:
        """Keyword/hybrid search within a namespace (budgeted)."""
        ...

    async def list_entries(
        self,
        *,
        namespace: tuple[str, ...],
        limit: int = 32,
    ) -> list[dict[str, object]]:
        """List entries in a namespace (newest first); used by memory_audit (070 CMD3)."""
        ...

    async def forget(self, *, namespace: tuple[str, ...], key: str) -> bool:
        """Delete one memory item; returns True when a row was removed."""
        ...

    async def clear_namespace(
        self,
        *,
        user_id: str,
        namespaces: tuple[tuple[str, ...], ...] | None = None,
    ) -> int:
        """Bulk-delete medium rows for ``user_id`` (RLS); optional namespace filter.

        ``namespaces=None`` clears every medium entry owned by the user.
        Returns deleted row count.
        """
        ...
