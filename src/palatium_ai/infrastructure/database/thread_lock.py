# src/palatium_ai/infrastructure/database/thread_lock.py

"""Один замок на тред для всех писателей его состояния (реплики и ``sessions.context``).

Зачем общий модуль. До него блокировку брал только ``PostgresDialogTurnStore``: два
одновременных хода в одном треде сериализовали ``seq``, но **не** общий JSONB
``sessions.context``. ``SessionRepository.touch_session`` — merge read-modify-write:
два хода читают один словарь, каждый дописывает свой ключ, коммитится последний, и
ключ первого исчезает. Версия ``TurnState`` этот случай не ловит: обе записи прошли
проверку версии до коммита.

Ключ обязан быть тем же, что у реплик: разные пространства имён не сериализовали бы
``append_turn`` относительно ``touch_session``, а восстановление/санация как раз
пишут и реплики, и состояние.

``pg_advisory_xact_lock`` держится до коммита транзакции — блокировка живёт в БД и
видна всем воркерам, а не только процессу, который её взял.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import text

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

#: Пространство имён advisory-блокировки треда. Одно для реплик и ``sessions.context``.
THREAD_LOCK_NAMESPACE = "palatium.thread"


async def lock_thread(session: AsyncSession, *, thread_id: str) -> None:
    """Взять транзакционную блокировку треда; освобождается коммитом/откатом."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:namespace), hashtext(:thread_id))"),
        {"namespace": THREAD_LOCK_NAMESPACE, "thread_id": thread_id},
    )


__all__ = ["THREAD_LOCK_NAMESPACE", "lock_thread"]
