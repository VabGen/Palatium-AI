# src/palatium_ai/infrastructure/database/connector_secret_repository.py

"""Postgres ``ConnectorSecretStorePort`` с FORCE RLS (ADR-0043 S4.1).

Адаптер намеренно не умеет расшифровывать: он принимает и отдаёт шифротекст. Ключ живёт
в ``ConnectorSecretBox`` (core), поэтому репозиторий нельзя использовать, чтобы обойти
шифрование, — у него нет ключа.

Каждый запрос связывает ``palatium.user_id`` на транзакцию. Политика таблицы — вторая
линия защиты за явным предикатом: забытый ``WHERE user_id`` не откроет чужой секрет.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from palatium_ai.infrastructure.database.models import ConnectorSecretORM
from palatium_ai.infrastructure.database.rls import set_rls_user_scope

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


def _scope(user_id: str) -> str:
    uid = (user_id or "").strip()
    if not uid:
        msg = "connector secret scope requires non-empty user_id"
        raise ValueError(msg)
    return uid


def _ref(secret_ref: str) -> str:
    ref = (secret_ref or "").strip()
    if not ref:
        msg = "connector secret requires non-empty secret_ref"
        raise ValueError(msg)
    return ref


class PostgresConnectorSecretRepository:
    """Шифротексты токенов одного пользователя."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def put_secret(self, *, user_id: str, secret_ref: str, sealed: str) -> None:
        uid = _scope(user_id)
        ref = _ref(secret_ref)
        payload = (sealed or "").strip()
        if not payload:
            msg = "connector secret ciphertext must not be empty"
            raise ValueError(msg)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, uid)
            statement = pg_insert(ConnectorSecretORM).values(
                user_id=uid,
                secret_ref=ref,
                ciphertext=payload,
                key_version=1,
            )
            # Повторный вход перезаписывает токены того же коннектора: хранить историю
            # доступов незачем, а лишняя строка создала бы неоднозначность «какой из
            # токенов действующий».
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=["user_id", "secret_ref"],
                    set_={
                        "ciphertext": statement.excluded.ciphertext,
                        "key_version": statement.excluded.key_version,
                        "updated_at": text("TIMEZONE('utc', now())"),
                    },
                )
            )
            await session.commit()

    async def get_secret(self, *, user_id: str, secret_ref: str) -> str | None:
        uid = _scope(user_id)
        ref = _ref(secret_ref)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, uid)
            value = await session.scalar(
                select(ConnectorSecretORM.ciphertext).where(
                    ConnectorSecretORM.user_id == uid,
                    ConnectorSecretORM.secret_ref == ref,
                )
            )
            return value or None

    async def delete_secret(self, *, user_id: str, secret_ref: str) -> bool:
        uid = _scope(user_id)
        ref = _ref(secret_ref)
        async with self._session_factory() as session:
            await set_rls_user_scope(session, uid)
            result = await session.execute(
                delete(ConnectorSecretORM).where(
                    ConnectorSecretORM.user_id == uid,
                    ConnectorSecretORM.secret_ref == ref,
                )
            )
            await session.commit()
            return int(getattr(result, "rowcount", 0) or 0) > 0
