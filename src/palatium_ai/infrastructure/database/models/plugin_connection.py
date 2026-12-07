# src/palatium_ai/infrastructure/database/models/plugin_connection.py

"""Связь пользователь ↔ коннектор (FORCE RLS по ``user_id``, ADR-0043 S4.0).

Одна строка — «этот пользователь когда-то разрешил этому коннектору доступ». Токенов
здесь нет и не будет: строка обслуживает карточку каталога (состояние, срок, scopes) и
служит адресом для секрет-стора (``secret_ref``). Иначе любое чтение связи — включая
рендер витрины — становилось бы чтением секрета.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, Text, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from palatium_ai.infrastructure.database.base import DEFAULT_DB_SCHEMA, Base


class PluginConnectionORM(Base):
    """Состояние доступа к коннектору для одного пользователя."""

    __tablename__ = "plugin_connections"
    __table_args__ = ({"schema": DEFAULT_DB_SCHEMA},)

    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    plugin_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    #: Провенанс: какой workspace создал связь. Чтение всегда скоуплено по пользователю.
    org_id: Mapped[str] = mapped_column(String(128), nullable=False, server_default="")
    #: ``not_connected`` | ``connected`` | ``expired`` — закрытый словарь (CHECK в БД).
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="not_connected")
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Когда связь умирает (refresh token), а не когда протухает access token.
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Права, на которые пользователь согласился. Пустой список — «связь без scope».
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'::text[]"))
    #: Адрес токенов в секрет-сторе. Значение пишет S4.1; до неё столбец пуст.
    secret_ref: Mapped[str | None] = mapped_column(String(256), nullable=True)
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
