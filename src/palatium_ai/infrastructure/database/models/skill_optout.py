# src/palatium_ai/infrastructure/database/models/skill_optout.py

"""Skill opt-out persistence model (FORCE RLS by user_id)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, text
from sqlalchemy.orm import Mapped, mapped_column

from palatium_ai.infrastructure.database.base import DEFAULT_DB_SCHEMA, Base


class SkillOptoutORM(Base):
    """One row = one skill the user removed from their workspace catalog.

    Default is "installed": absence of a row means the shipped skill is available.
    """

    __tablename__ = "skill_optouts"
    __table_args__ = ({"schema": DEFAULT_DB_SCHEMA},)

    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(128), primary_key=True, server_default="")
    skill_name: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("TIMEZONE('utc', now())"),
    )
