# docs/hardening/drafts/drop_memory_items.py

"""Drop legacy ``palatium_ai.memory_items`` — DRAFT, separate PR, NOT a revision.

Why this file lives under ``docs/hardening/drafts/`` and not in ``alembic/versions/``:

* the owner has not yet run ``SELECT count(*) FROM palatium_ai.memory_items`` on the
  target database, and a migration that silently destroys rows is not a migration;
* a file in ``alembic/versions/`` is picked up by ``alembic upgrade head`` — the very
  thing this draft must not do until that count is known. ``docs/hardening/**`` is
  outside both the Alembic script tree and the ruff/mypy roots, so the draft cannot be
  applied or linted as if it were shipped;
* the table is legacy (nothing reads ``MemoryItemORM`` outside the model and its export),
  so the PR that ships this file also deletes ``models/memory_item.py`` and its
  ``__init__`` export — schema and ORM must leave together.

Current Alembic head is ``q7r8s9t0u1v2`` (``alembic heads``); this draft is the *next*
revision and stays inert until it is moved. The id was renamed from ``p6q7r8s9t0u1``,
which collided with the already-shipped ``attachments.insert_seq`` migration: two files
with one revision id make ``alembic upgrade head`` ambiguous.

To ship: after the owner reports ``count(*) = 0``, copy this file to
``alembic/versions/r8s9t0u1v2w3_drop_memory_items.py`` (keeping the ids below), delete
the ORM, and run ``alembic upgrade head`` followed by ``alembic downgrade -1`` on a
disposable database.

Revision ID: r8s9t0u1v2w3
Revises: q7r8s9t0u1v2
"""

from __future__ import annotations

import sqlalchemy as sa

from sqlalchemy.dialects import postgresql

from alembic import op

revision = "r8s9t0u1v2w3"
down_revision = "q7r8s9t0u1v2"
branch_labels = None
depends_on = None

SCHEMA_NAME = "palatium_ai"
TABLE_NAME = "memory_items"
NAMESPACE_INDEX = "ix_memory_items_namespace"
FTS_INDEX = "ix_memory_items_search_fts"


def upgrade() -> None:
    """Drop the legacy table, but only when it is empty (fail-closed guard)."""
    op.execute(
        f"""
        DO $$
        DECLARE row_count bigint;
        BEGIN
          IF to_regclass('{SCHEMA_NAME}.{TABLE_NAME}') IS NULL THEN
            RETURN;
          END IF;
          EXECUTE 'SELECT count(*) FROM {SCHEMA_NAME}.{TABLE_NAME}' INTO row_count;
          IF row_count > 0 THEN
            RAISE EXCEPTION
              'Refusing to drop {SCHEMA_NAME}.{TABLE_NAME}: % row(s) present. '
              'Export them first (or migrate them into memory.entries) and re-run.', row_count;
          END IF;
        END
        $$;
        """
    )
    op.execute(f"DROP INDEX IF EXISTS {SCHEMA_NAME}.{FTS_INDEX}")
    op.drop_index(NAMESPACE_INDEX, table_name=TABLE_NAME, schema=SCHEMA_NAME)
    op.drop_table(TABLE_NAME, schema=SCHEMA_NAME)


def downgrade() -> None:
    """Recreate the empty legacy table; the rows are gone and cannot be restored."""
    op.create_table(
        TABLE_NAME,
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("namespace", sa.String(length=512), nullable=False),
        sa.Column("key", sa.String(length=256), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("search_text", sa.Text(), nullable=False, server_default=""),
        sa.UniqueConstraint("namespace", "key", name="uq_memory_items_namespace_key"),
        schema=SCHEMA_NAME,
    )
    op.create_index(NAMESPACE_INDEX, TABLE_NAME, ["namespace"], schema=SCHEMA_NAME)
    op.execute(
        f"""
        CREATE INDEX IF NOT EXISTS {FTS_INDEX}
        ON {SCHEMA_NAME}.{TABLE_NAME}
        USING GIN (to_tsvector('simple', search_text))
        """
    )
