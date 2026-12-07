"""User-scoped skill opt-outs (FORCE RLS by user_id).

A product skill lives on disk (``skills/procedural``). The user's workspace starts with
*every* shipped skill enabled, so this table stores only the exceptions — a row means
"this user removed this skill from their catalog". Absence of a row is the default
(installed), which keeps existing agent behaviour intact on day one and makes the write
path a single idempotent statement.

Revision ID: s0u1v2w3x4y5
Revises: r9t0u1v2w3x4
Create Date: 2026-12-05 01:45:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "s0u1v2w3x4y5"
down_revision = "r9t0u1v2w3x4"
branch_labels = None
depends_on = None

SCHEMA_NAME = "palatium_ai"
TABLE_NAME = "skill_optouts"
APP_ROLE = "palatium_app"
POLICY_NAME = "skill_optouts_user_isolation"

# Fail-closed: unset/empty palatium.user_id → no rows (060).
_POLICY_PREDICATE = (
    "nullif(current_setting('palatium.user_id', true), '') IS NOT NULL AND user_id = current_setting('palatium.user_id', true)"
)


def upgrade() -> None:
    """Create skill_optouts with FORCE RLS."""
    op.create_table(
        TABLE_NAME,
        sa.Column("user_id", sa.String(length=128), nullable=False),
        # Org is kept for provenance (which workspace first recorded the removal); the
        # read path scopes by user only, because the prompt knows just ``user_id``.
        sa.Column("org_id", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("skill_name", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("TIMEZONE('utc', now())"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("user_id", "org_id", "skill_name", name=op.f("pk_skill_optouts")),
        schema=SCHEMA_NAME,
    )

    op.execute(f"ALTER TABLE {SCHEMA_NAME}.{TABLE_NAME} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {SCHEMA_NAME}.{TABLE_NAME} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY {POLICY_NAME} ON {SCHEMA_NAME}.{TABLE_NAME}
        FOR ALL
        USING ({_POLICY_PREDICATE})
        WITH CHECK ({_POLICY_PREDICATE})
        """
    )
    op.execute(
        f"""
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
            GRANT USAGE ON SCHEMA {SCHEMA_NAME} TO {APP_ROLE};
            GRANT SELECT, INSERT, UPDATE, DELETE ON {SCHEMA_NAME}.{TABLE_NAME} TO {APP_ROLE};
          END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    """Drop skill_optouts."""
    op.execute(f"DROP POLICY IF EXISTS {POLICY_NAME} ON {SCHEMA_NAME}.{TABLE_NAME}")
    op.drop_table(TABLE_NAME, schema=SCHEMA_NAME)
