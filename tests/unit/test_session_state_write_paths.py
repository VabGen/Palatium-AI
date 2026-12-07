# tests/unit/test_session_state_write_paths.py

"""Все пути записи ``sessions.context`` проходят через один замок треда (CAS-долг).

Почему тест на «конкурентный save» ничего не доказывает: он проверяет один класс
(``SessionContextTurnStateRepo``) и только тот сценарий, который сам же и срежиссировал.
Реальный дефект — lost update на общем JSONB: путь записи может быть **другим**
(клиентский PATCH, HITL-резолюция, sticky-clear, проекция TurnState), и версия TurnState
его не увидит.

Доказывается не тестом, а структурой:

* в ``src/`` есть ровно один прямой писатель ``sessions.context`` —
  ``SessionRepository.touch_session`` (merge read-modify-write);
* этот писатель берёт ``pg_advisory_xact_lock`` по ключу ``palatium.thread`` **до** чтения
  строки, в той же транзакции;
* тот же ключ берут писатели реплик, поэтому ``append_turn`` и запись состояния не
  расходятся между собой.

Тест фиксирует эти три факта и падает, если появится второй писатель контекста или
блокировка будет снята. Он не заменяет собой нагрузочную проверку на реальном Postgres —
он не даёт долгу вернуться молча.
"""

from __future__ import annotations

import re

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from palatium_ai.infrastructure.database import thread_lock
from palatium_ai.infrastructure.database.models.session import SessionORM
from palatium_ai.infrastructure.database.repositories import SessionRepository
from palatium_ai.infrastructure.database.thread_lock import lock_thread
from palatium_ai.infrastructure.memory import dialog_turn_store

_SRC = Path(__file__).resolve().parents[2] / "src"
#: Единственный модуль, которому разрешено писать словарь контекста напрямую.
_CONTEXT_WRITER = "palatium_ai/infrastructure/database/repositories.py"
#: Модули, которые передают ``context_patch``: все обязаны идти через порт ``touch_session``.
_CONTEXT_PATCH_CALLERS = {
    "palatium_ai/application/services/session_service.py",
    "palatium_ai/presentation/api/routers/sessions.py",
    "palatium_ai/presentation/security/ownership.py",
    "palatium_ai/application/services/intent_service.py",
    "palatium_ai/application/services/intent_graph_runner.py",
    "palatium_ai/application/services/intent_hitl_flow.py",
    "palatium_ai/application/services/turn_state_session_repo.py",
    # P2 TaskState: the goal/coverage state is committed through the same port, so the
    # advisory lock still serialises it against HITL resolution and sticky-clear.
    "palatium_ai/application/services/task_state_service.py",
}


class _Result:
    def __init__(self, row: SessionORM | None) -> None:
        self._row = row

    def scalar_one_or_none(self) -> SessionORM | None:
        return self._row


class _FakeSession:
    """Записывает выполненные операторы в порядке вызова — порядок и есть предмет теста."""

    def __init__(self, row: SessionORM | None) -> None:
        self.executed: list[tuple[str, dict[str, Any] | None]] = []
        self._row = row

    async def execute(self, statement: object, params: dict[str, Any] | None = None) -> _Result:
        self.executed.append((str(statement), params))
        return _Result(self._row)

    def add(self, entity: object) -> None:  # pragma: no cover — create-path не в этом тесте
        raise AssertionError("create-path не должен выполняться: строка уже есть")

    async def commit(self) -> None:
        return None

    async def refresh(self, entity: object) -> None:
        return None

    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False


def _row(thread_id: str = "thread-1") -> SessionORM:
    now = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
    return SessionORM(
        id=uuid4(),
        thread_id=thread_id,
        status="active",
        title=None,
        project_id=None,
        user_id=None,
        context={"pending_attachment_ids": ""},
        created_at=now,
        updated_at=now,
    )


@pytest.mark.asyncio()
async def test_touch_session_locks_the_thread_before_the_context_merge() -> None:
    row = _row()
    session = _FakeSession(row)
    repository = SessionRepository(session_factory=lambda: session)

    await repository.touch_session(thread_id="thread-1", context_patch={"turn_state": {"version": 1}})

    assert len(session.executed) >= 2, "ожидались блокировка и SELECT строки сессии"
    lock_sql, lock_params = session.executed[0]
    assert "pg_advisory_xact_lock" in lock_sql
    assert lock_params == {"namespace": thread_lock.THREAD_LOCK_NAMESPACE, "thread_id": "thread-1"}
    assert "SELECT" in session.executed[1][0].upper(), "SELECT обязан идти после блокировки"
    # Merge выполняется поверх строки, прочитанной под замком.
    assert row.context["turn_state"] == {"version": 1}
    assert row.context["pending_attachment_ids"] == "", "чужие ключи не теряются"


def test_turn_rows_and_session_context_share_one_lock_function() -> None:
    """Разные пространства имён не сериализовали бы ``append_turn`` относительно ``touch_session``."""
    assert dialog_turn_store.lock_thread is lock_thread
    assert thread_lock.THREAD_LOCK_NAMESPACE == "palatium.thread"


def test_no_second_direct_writer_of_the_session_context_exists() -> None:
    """Второй ``entity.context = ...`` обошёл бы замок — это и есть возврат долга."""
    writers = sorted(
        path.relative_to(_SRC).as_posix()
        for path in _SRC.rglob("*.py")
        if re.search(r"\.context\s*=\s*", path.read_text(encoding="utf-8"))
    )

    assert writers == [_CONTEXT_WRITER]


def test_every_context_patch_caller_goes_through_the_session_port() -> None:
    callers = {
        path.relative_to(_SRC).as_posix() for path in _SRC.rglob("*.py") if "context_patch=" in path.read_text(encoding="utf-8")
    }

    assert callers == _CONTEXT_PATCH_CALLERS
    for relative in sorted(callers):
        text = (_SRC / relative).read_text(encoding="utf-8")
        assert "touch_session" in text, f"{relative} передаёт context_patch в обход порта"
