"""Add attachments.origin + source_task_id (ADR-0040).

A generated export (PDF/DOCX rendered from an answer) is a first-class attachment
row, so the file list can come from the server instead of from client-side message
state. ``origin`` defaults to ``uploaded``: every pre-existing row keeps its meaning
and no backfill is needed.

Revision ID: u2v3w4x5y6z7
Revises: t1u2v3w4x5y6
Create Date: 2026-12-07 14:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "u2v3w4x5y6z7"
down_revision = "t1u2v3w4x5y6"
branch_labels = None
depends_on = None

SCHEMA_NAME = "palatium_ai"
TABLE_NAME = "attachments"


def upgrade() -> None:
    """Record provenance; nullable task id keeps uploads untouched."""
    op.add_column(
        TABLE_NAME,
        sa.Column(
            "origin",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'uploaded'"),
        ),
        schema=SCHEMA_NAME,
    )
    # No index: dedupe reads are thread-scoped and bounded by the thread's row
    # count, so a two-column index would cost writes without a read win.
    op.add_column(
        TABLE_NAME,
        sa.Column("source_task_id", sa.String(length=128), nullable=True),
        schema=SCHEMA_NAME,
    )


def downgrade() -> None:
    """Drop provenance columns; generated rows degrade to plain attachments."""
    op.drop_column(TABLE_NAME, "source_task_id", schema=SCHEMA_NAME)
    op.drop_column(TABLE_NAME, "origin", schema=SCHEMA_NAME)
