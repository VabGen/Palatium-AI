"""User-authored skills (FORCE RLS by user_id).

Stage 3b of the Skills surface: a skill the user created from their own documents is
private to them, and the API container is read-only, so the folder (``SKILL.md`` +
optional ``reference.md``) is stored as text under the owner's scope. Reads and writes
both bind ``palatium.user_id``; the policy is forced, so a foreign row is invisible even
to a query that forgets the predicate.

Revision ID: t1u2v3w4x5y6
Revises: s0u1v2w3x4y5
Create Date: 2026-12-05 02:20:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "t1u2v3w4x5y6"
down_revision = "s0u1v2w3x4y5"
branch_labels = None
depends_on = None

SCHEMA_NAME = "palatium_ai"
TABLE_NAME = "user_skills"
APP_ROLE = "palatium_app"
POLICY_NAME = "user_skills_user_isolation"

# Fail-closed: unset/empty palatium.user_id → no rows (060).
_POLICY_PREDICATE = (
    "nullif(current_setting('palatium.user_id', true), '') IS NOT NULL AND user_id = current_setting('palatium.user_id', true)"
)


def upgrade() -> None:
    """Create user_skills with FORCE RLS."""
    op.create_table(
        TABLE_NAME,
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        # Provenance only (which workspace created it); the read path scopes by user.
        sa.Column("org_id", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("description", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("version", sa.String(length=32), nullable=False, server_default="0.1.0"),
        sa.Column("category", sa.String(length=32), nullable=True),
        sa.Column("skill_md", sa.Text(), nullable=False),
        sa.Column("reference_md", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("TIMEZONE('utc', now())"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("TIMEZONE('utc', now())"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("user_id", "name", name=op.f("pk_user_skills")),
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
    """Drop user_skills."""
    op.execute(f"DROP POLICY IF EXISTS {POLICY_NAME} ON {SCHEMA_NAME}.{TABLE_NAME}")
    op.drop_table(TABLE_NAME, schema=SCHEMA_NAME)
