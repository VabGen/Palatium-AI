"""Connector ↔ user links (FORCE RLS by user_id), ADR-0043 S4.0.

A connector card needs two facts it cannot invent: what the deployment configured and what
the *caller* allowed. This table holds the second one per user, so the catalog answers per
request instead of per process — and a stale in-memory cache cannot show one user's
connection to another.

No tokens here. ``secret_ref`` is a pointer into the secret store (written in S4.1); the row
itself is readable by the UI and by telemetry, which is exactly why it must never hold
credential material.

The schema is designed once for S4.1: ``expires_at`` (connection death, not access-token
TTL), ``scopes`` (what the user consented to) and ``secret_ref`` are the columns the OAuth
exchange needs, so wiring tokens in does not require a second migration.

Revision ID: v3w4x5y6z7a8
Revises: u2v3w4x5y6z7
Create Date: 2026-12-07 23:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "v3w4x5y6z7a8"
down_revision = "u2v3w4x5y6z7"
branch_labels = None
depends_on = None

SCHEMA_NAME = "palatium_ai"
TABLE_NAME = "plugin_connections"
APP_ROLE = "palatium_app"
POLICY_NAME = "plugin_connections_user_isolation"

# Fail-closed: unset/empty palatium.user_id → no rows (060). A connector link is a
# user's grant of access; a query without a scope must see none of them.
_POLICY_PREDICATE = (
    "nullif(current_setting('palatium.user_id', true), '') IS NOT NULL "
    "AND user_id = current_setting('palatium.user_id', true)"
)


def upgrade() -> None:
    """Create plugin_connections with FORCE RLS and a closed status vocabulary."""
    op.create_table(
        TABLE_NAME,
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("plugin_id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="not_connected"),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scopes", sa.ARRAY(sa.Text()), nullable=False, server_default=sa.text("'{}'::text[]")),
        sa.Column("secret_ref", sa.String(length=256), nullable=True),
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
        sa.PrimaryKeyConstraint("user_id", "plugin_id", name=op.f("pk_plugin_connections")),
        sa.CheckConstraint(
            "status IN ('not_connected', 'connected', 'expired')",
            name=op.f("ck_plugin_connections_status"),
        ),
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
    """Drop plugin_connections."""
    op.execute(f"DROP POLICY IF EXISTS {POLICY_NAME} ON {SCHEMA_NAME}.{TABLE_NAME}")
    op.drop_table(TABLE_NAME, schema=SCHEMA_NAME)
