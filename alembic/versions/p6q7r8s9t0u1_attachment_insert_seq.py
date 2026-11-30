"""Attachments: DB-assigned insertion order for a true total read order.

Revision ID: p6q7r8s9t0u1
Revises: o5p6q7r8s9t0
Create Date: 2026-11-26 19:20:00.000000

``created_at DESC, id`` made the registry order *total*, but ``id`` is a UUIDv4: the tie was
broken arbitrarily, and ``AttachmentRepository.list_for_thread`` promises "newest first" while
the resolver's third sort key is "position in the registry" (SPEC-002 §12 п.3). Two files that
land in the same second are exactly the case where a human expects "the one added later is
newer", so the tie-break becomes insertion order — assigned by the database, never by Python
(two app replicas would otherwise disagree).

Backfill: legacy rows get ``row_number()`` over ``(created_at, id)``, which reproduces the
previous order exactly, so deploying this migration cannot reshuffle an existing choice card.
The sequence is then set past the maximum, so new rows continue the numbering.

RLS note: ``attachments`` runs under ``FORCE ROW LEVEL SECURITY``, which subjects the table
owner to the policy too. A backfill that does not bind ``palatium.user_id`` would update zero
rows and *silently* leave every legacy row NULL (then NOT NULL fails, which is at least loud,
but the migration should not depend on that). FORCE is therefore lifted inside this
transaction — DDL takes an ACCESS EXCLUSIVE lock, so no concurrent reader observes the gap —
and restored before the column becomes NOT NULL.

Cost: one transaction holds ``ACCESS EXCLUSIVE`` on ``attachments`` from ``ADD COLUMN`` to
``COMMIT``, and the UPDATE rewrites every row; readers are blocked, not just writers. The
bounded path is for a table under ~1M rows / ~1 GiB. Above that, use the batched procedure
in ``docs/hardening/attachment-insert-seq-migration.md`` (pre-check SQL, batches outside
Alembic, ``CHECK … NOT VALID`` + ``VALIDATE CONSTRAINT`` instead of a long ``SET NOT NULL``).
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "p6q7r8s9t0u1"
down_revision = "o5p6q7r8s9t0"
branch_labels = None
depends_on = None

SCHEMA_NAME = "palatium_ai"
TABLE_NAME = "attachments"
COLUMN_NAME = "insert_seq"
SEQUENCE_NAME = "attachments_insert_seq_seq"
APP_ROLE = "palatium_app"

_QUALIFIED_TABLE = f"{SCHEMA_NAME}.{TABLE_NAME}"
_QUALIFIED_SEQUENCE = f"{SCHEMA_NAME}.{SEQUENCE_NAME}"


def upgrade() -> None:
    """Add monotonic insertion order, backfill it, and let the database keep assigning it."""
    op.add_column(
        TABLE_NAME,
        sa.Column(COLUMN_NAME, sa.BigInteger(), nullable=True),
        schema=SCHEMA_NAME,
    )
    op.execute(f"ALTER TABLE {_QUALIFIED_TABLE} NO FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        UPDATE {_QUALIFIED_TABLE} AS a
        SET {COLUMN_NAME} = ordered.position
        FROM (
            SELECT id, row_number() OVER (ORDER BY created_at ASC, id ASC) AS position
            FROM {_QUALIFIED_TABLE}
        ) AS ordered
        WHERE a.id = ordered.id
        """
    )
    op.execute(f"ALTER TABLE {_QUALIFIED_TABLE} FORCE ROW LEVEL SECURITY")

    op.execute(f"CREATE SEQUENCE {_QUALIFIED_SEQUENCE}")
    # The third argument is ``false``: return the given value on the next nextval() call, so
    # the first new row continues right after the backfilled maximum (0 + 1 for an empty table).
    op.execute(
        f"SELECT setval('{_QUALIFIED_SEQUENCE}', coalesce((SELECT max({COLUMN_NAME}) FROM {_QUALIFIED_TABLE}), 0) + 1, false)"
    )
    op.alter_column(
        TABLE_NAME,
        COLUMN_NAME,
        schema=SCHEMA_NAME,
        nullable=False,
        server_default=sa.text(f"nextval('{_QUALIFIED_SEQUENCE}')"),
    )

    # ``nextval`` runs as the inserting role, and the app role holds no rights on the
    # sequence by default: without USAGE every attachment insert would fail with 42501.
    op.execute(
        f"""
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
            GRANT USAGE, SELECT ON SEQUENCE {_QUALIFIED_SEQUENCE} TO {APP_ROLE};
          END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    """Drop the sequence, the default and the column; the old order is unaffected."""
    op.alter_column(TABLE_NAME, COLUMN_NAME, schema=SCHEMA_NAME, server_default=None)
    op.drop_column(TABLE_NAME, COLUMN_NAME, schema=SCHEMA_NAME)
    op.execute(f"DROP SEQUENCE IF EXISTS {_QUALIFIED_SEQUENCE}")
