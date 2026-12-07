# src/palatium_ai/infrastructure/database/plugin_connection_repository.py

"""Postgres-адаптер ``PluginConnectionStorePort`` с FORCE RLS (ADR-0043 S4.0).

Репозиторий **только читает**. Это не упущение: до S4.1 в продукте нет ни одного пути,
который мог бы сделать связь ``connected``, — OAuth-обмен ещё не написан. Тесты,
которым нужно состояние «связь есть» или «связь истекла», пишут строку напрямую под
скоупом владельца (``tests/integration/test_plugin_connections_postgres.py``), поэтому
`connected` нельзя случайно выставить продовым кодом и показать «Использовать» там, где
входа не было.

Каждый запрос связывает ``palatium.user_id`` на транзакцию, а политика таблицы — вторая
линия защиты за явным предикатом: забытый ``WHERE user_id`` не откроет чужую связь.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from sqlalchemy import select

from palatium_ai.domain.integrations.connection import PluginConnection, PluginConnectionState
from palatium_ai.infrastructure.database.models import PluginConnectionORM
from palatium_ai.infrastructure.database.rls import set_rls_user_scope

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


def _clean(value: str | None) -> str:
    return (value or "").strip()


def _to_record(row: PluginConnectionORM) -> PluginConnection:
    return PluginConnection(
        plugin_id=row.plugin_id,
        status=cast("PluginConnectionState", row.status),
        connected_at=row.connected_at,
        expires_at=row.expires_at,
        scopes=tuple(row.scopes or ()),
        secret_ref=row.secret_ref,
    )


class PostgresPluginConnectionRepository:
    """Связи коннекторов для одного пользователя."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def list_connections(self, *, user_id: str) -> tuple[PluginConnection, ...]:
        uid = _clean(user_id)
        if not uid:
            msg = "connector scope requires non-empty user_id"
            raise ValueError(msg)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, uid)
            rows = (
                (await session.execute(select(PluginConnectionORM).where(PluginConnectionORM.user_id == uid)))
                .scalars()
                .all()
            )
            return tuple(_to_record(row) for row in rows)
