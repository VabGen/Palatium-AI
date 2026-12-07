# src/palatium_ai/infrastructure/database/models/user_skill.py

"""User-authored skill persistence model (FORCE RLS by user_id)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from palatium_ai.infrastructure.database.base import DEFAULT_DB_SCHEMA, Base


class UserSkillORM(Base):
    """One row = one skill the user created from their own documents.

    The folder is stored as its two markdown files (``SKILL.md`` + optional
    ``reference.md``) instead of a directory on disk: the API container is read-only and a
    per-user filesystem tree would leak across tenants on one host.
    """

    __tablename__ = "user_skills"
    __table_args__ = ({"schema": DEFAULT_DB_SCHEMA},)

    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    #: Provenance only (which workspace created it); reads scope by user.
    org_id: Mapped[str] = mapped_column(String(128), nullable=False, server_default="")
    description: Mapped[str] = mapped_column(String(500), nullable=False, server_default="")
    version: Mapped[str] = mapped_column(String(32), nullable=False, server_default="0.1.0")
    #: Declared area; ``NULL`` = the skill claims none (the UI must not invent one).
    category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    skill_md: Mapped[str] = mapped_column(Text, nullable=False)
    reference_md: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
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
