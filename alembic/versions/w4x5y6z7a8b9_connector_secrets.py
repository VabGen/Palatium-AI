"""Connector token secret store (FORCE RLS by user_id), ADR-0043 S4.1.

A token is the key to someone else's mailbox: it outlives the request that fetched it and
must survive a database dump only as ciphertext. This table holds that ciphertext, keyed by
``(user_id, secret_ref)``; the readable ``plugin_connections`` row keeps the pointer, not
the payload.

RLS mirrors ``plugin_connections``: the policy compares ``user_id`` with the transaction-
local ``palatium.user_id`` and is fail-closed when the setting is unset. A repository bug
therefore reads no secret rather than someone else's.

``key_version`` is written now, used later: rotating ``CONNECTORS_SECRET_KEY`` needs to know
which rows the old key can still open.

Revision ID: w4x5y6z7a8b9
Revises: v3w4x5y6z7a8
Create Date: 2026-12-08 09:20:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "w4x5y6z7a8b9"
down_revision = "v3w4x5y6z7a8"
branch_labels = None
depends_on = None

SCHEMA_NAME = "palatium_ai"
TABLE_NAME = "connector_secrets"
APP_ROLE = "palatium_app"
POLICY_NAME = "connector_secrets_user_isolation"

# Fail-closed: unset/empty palatium.user_id → no rows (060). A token without an owner scope
# must never be readable, not even by an operator query that forgot the predicate.
_POLICY_PREDICATE = (
    "nullif(current_setting('palatium.user_id', true), '') IS NOT NULL AND user_id = current_setting('palatium.user_id', true)"
)


def upgrade() -> None:
    """Create connector_secrets with FORCE RLS and a closed key-version floor."""
    op.create_table(
        TABLE_NAME,
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("secret_ref", sa.String(length=256), nullable=False),
        sa.Column("ciphertext", sa.Text(), nullable=False),
        sa.Column("key_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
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
        sa.PrimaryKeyConstraint("user_id", "secret_ref", name=op.f("pk_connector_secrets")),
        sa.CheckConstraint("key_version >= 1", name=op.f("ck_connector_secrets_key_version")),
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
    """Drop connector_secrets (tokens are not recoverable — that is the point)."""
    op.execute(f"DROP POLICY IF EXISTS {POLICY_NAME} ON {SCHEMA_NAME}.{TABLE_NAME}")
    op.drop_table(TABLE_NAME, schema=SCHEMA_NAME)
