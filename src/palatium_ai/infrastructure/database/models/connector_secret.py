# src/palatium_ai/infrastructure/database/models/connector_secret.py

"""Зашифрованные токены коннектора (FORCE RLS по ``user_id``, ADR-0043 S4.1).

Строка — это **шифротекст**, а не токен: ``ConnectorSecretBox`` запечатывает JSON с
``access_token``/``refresh_token`` до записи, а associated data привязывает шифротекст к
паре ``(user_id, plugin_id)``. Отдельная таблица, а не колонка в ``plugin_connections``:
витрина читает связи целиком на каждый запрос каталога, и токен в этой выборке означал бы,
что обычный рендер карточки тянет секрет из базы.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from palatium_ai.infrastructure.database.base import DEFAULT_DB_SCHEMA, Base


class ConnectorSecretORM(Base):
    """Шифротекст токенов по адресу ``(user_id, secret_ref)``."""

    __tablename__ = "connector_secrets"
    __table_args__ = ({"schema": DEFAULT_DB_SCHEMA},)

    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    #: Адрес секрета из ``plugin_connections.secret_ref`` (``connector:<plugin_id>``).
    secret_ref: Mapped[str] = mapped_column(String(256), primary_key=True)
    #: ``v1.<nonce>.<ciphertext>`` — формат знает только ``ConnectorSecretBox``.
    ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    #: Версия схемы шифрования: ротация ключа сможет читать старые строки.
    key_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("TIMEZONE('utc', now())"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("TIMEZONE('utc', now())"),
    )
