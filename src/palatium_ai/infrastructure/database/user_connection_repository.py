# src/palatium_ai/infrastructure/database/user_connection_repository.py

"""Postgres-адаптер ``PluginConnectionStorePort`` с FORCE RLS (ADR-0043 S4.0/S4.1).

Чтение обслуживает витрину, запись — только OAuth-обмен S4.1: строку ``connected``
создаёт успешный callback у провайдера, а не какой-либо другой путь. Токенов здесь нет —
только ``secret_ref`` на ``connector_secrets``.

Таблица ``palatium_ai.user_connections``: ключ пары ``(user_id, plugin_id)``. Каждый
запрос связывает ``palatium.user_id`` на транзакцию, а политика таблицы — вторая линия
защиты за явным предикатом: забытый ``WHERE user_id`` не откроет чужую связь.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from sqlalchemy import delete, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from palatium_ai.domain.integrations.connection import PluginConnection, PluginConnectionState
from palatium_ai.infrastructure.database.models import UserConnectionORM
from palatium_ai.infrastructure.database.rls import set_rls_user_scope

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


def _clean(value: str | None) -> str:
    return (value or "").strip()


def _to_record(row: UserConnectionORM) -> PluginConnection:
    return PluginConnection(
        plugin_id=row.plugin_id,
        status=cast("PluginConnectionState", row.status),
        connected_at=row.connected_at,
        expires_at=row.expires_at,
        scopes=tuple(row.scopes or ()),
        secret_ref=row.secret_ref,
        account_label=row.account_label,
        last_error=row.last_error,
    )


class PostgresUserConnectionRepository:
    """Связи коннекторов для одного пользователя."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def list_connections(self, *, user_id: str) -> tuple[PluginConnection, ...]:
        uid = self._scope(user_id)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, uid)
            rows = (await session.execute(select(UserConnectionORM).where(UserConnectionORM.user_id == uid))).scalars().all()
            return tuple(_to_record(row) for row in rows)

    async def upsert_connection(
        self,
        *,
        user_id: str,
        org_id: str,
        connection: PluginConnection,
    ) -> None:
        """Записать связь после успешного входа (PK ``(user_id, plugin_id)``).

        ``connected_at`` перезаписывается вместе со статусом: это «когда пользователь дал
        текущее согласие», а не первая в истории попытка. ``expires_at`` пишется как есть,
        включая ``None`` — «срок неизвестен» не должен унаследовать старую дату.
        ``last_error`` и ``account_label`` тоже перезаписываются: успешный вход стирает
        прошлый отказ и ставит актуальный адрес.
        """
        uid = self._scope(user_id)
        plugin_id = self._plugin_id(connection.plugin_id)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, uid)
            statement = pg_insert(UserConnectionORM).values(
                user_id=uid,
                plugin_id=plugin_id,
                org_id=_clean(org_id),
                status=connection.status,
                account_label=connection.account_label,
                connected_at=connection.connected_at,
                expires_at=connection.expires_at,
                scopes=list(connection.scopes),
                secret_ref=connection.secret_ref,
                last_error=connection.last_error,
            )
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=["user_id", "plugin_id"],
                    set_={
                        "org_id": statement.excluded.org_id,
                        "status": statement.excluded.status,
                        "account_label": statement.excluded.account_label,
                        "connected_at": statement.excluded.connected_at,
                        "expires_at": statement.excluded.expires_at,
                        "scopes": statement.excluded.scopes,
                        "secret_ref": statement.excluded.secret_ref,
                        "last_error": statement.excluded.last_error,
                        "updated_at": text("TIMEZONE('utc', now())"),
                    },
                )
            )
            await session.commit()

    async def mark_expired(self, *, user_id: str, plugin_id: str, reason: str) -> bool:
        """Связь перестала работать: ``expired`` + машинный код, без потери аккаунта.

        Не удаляем строку: человек уже проходил вход, и «Войти» вместо «Переподключить»
        скрыл бы, что доступ сломался. Секрет при этом стирается отдельно — истёкший
        токен незачем хранить.
        """
        uid = self._scope(user_id)
        pid = self._plugin_id(plugin_id)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, uid)
            result = await session.execute(
                update(UserConnectionORM)
                .where(UserConnectionORM.user_id == uid, UserConnectionORM.plugin_id == pid)
                .values(status="expired", last_error=reason[:96], updated_at=text("TIMEZONE('utc', now())"))
            )
            await session.commit()
            return int(getattr(result, "rowcount", 0) or 0) > 0

    async def delete_connection(self, *, user_id: str, plugin_id: str) -> bool:
        """Удалить связь; повторный ``disconnect`` возвращает ``False``, а не падает."""
        uid = self._scope(user_id)
        pid = self._plugin_id(plugin_id)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, uid)
            result = await session.execute(
                delete(UserConnectionORM).where(
                    UserConnectionORM.user_id == uid,
                    UserConnectionORM.plugin_id == pid,
                )
            )
            await session.commit()
            return int(getattr(result, "rowcount", 0) or 0) > 0

    @staticmethod
    def _scope(user_id: str) -> str:
        uid = _clean(user_id)
        if not uid:
            msg = "connector scope requires non-empty user_id"
            raise ValueError(msg)
        return uid

    @staticmethod
    def _plugin_id(plugin_id: str) -> str:
        pid = _clean(plugin_id)
        if not pid:
            msg = "connector link requires non-empty plugin_id"
            raise ValueError(msg)
        return pid
