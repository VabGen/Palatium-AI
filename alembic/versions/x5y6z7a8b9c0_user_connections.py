"""Rename connector links to ``user_connections`` + account label, ADR-0043 S4.1.

The row is not a plugin installation: a connector is connected to *one user's* account, so
the table is named after the user, not the plugin. The new columns are what the card shows
without a second read: ``account_label`` ("which account is connected") and ``last_error``
(the machine code of the last refusal, e.g. ``refresh_rejected``).

Both are safe to expose: neither holds token material. Tokens stay in ``connector_secrets``
behind ``secret_ref``.

Revision ID: x5y6z7a8b9c0
Revises: w4x5y6z7a8b9
Create Date: 2026-12-08 16:40:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "x5y6z7a8b9c0"
down_revision = "w4x5y6z7a8b9"
branch_labels = None
depends_on = None

SCHEMA_NAME = "palatium_ai"
OLD_TABLE = "plugin_connections"
NEW_TABLE = "user_connections"
OLD_POLICY = "plugin_connections_user_isolation"
NEW_POLICY = "user_connections_user_isolation"


def upgrade() -> None:
    """Rename the table and its constraints, then add the two card columns."""
    op.execute(f"ALTER TABLE {SCHEMA_NAME}.{OLD_TABLE} RENAME TO {NEW_TABLE}")
    # Constraint and policy names follow the table: leaving the old names would make a
    # future migration that touches ``user_connections`` look like it touches two tables.
    op.execute(f"ALTER TABLE {SCHEMA_NAME}.{NEW_TABLE} RENAME CONSTRAINT pk_plugin_connections TO pk_user_connections")
    op.execute(
        f"ALTER TABLE {SCHEMA_NAME}.{NEW_TABLE} RENAME CONSTRAINT ck_plugin_connections_status TO ck_user_connections_status"
    )
    op.execute(f"ALTER POLICY {OLD_POLICY} ON {SCHEMA_NAME}.{NEW_TABLE} RENAME TO {NEW_POLICY}")
    op.add_column(
        NEW_TABLE,
        sa.Column("account_label", sa.String(length=320), nullable=True),
        schema=SCHEMA_NAME,
    )
    op.add_column(
        NEW_TABLE,
        sa.Column("last_error", sa.String(length=96), nullable=True),
        schema=SCHEMA_NAME,
    )
    # A label is not an identity: there is one row per (user, plugin) anyway, and an index
    # on an address would be a searchable list of who connected which mailbox.
    op.execute(
        f"""
        COMMENT ON COLUMN {SCHEMA_NAME}.{NEW_TABLE}.account_label IS
            'Mailbox/account label from OIDC userinfo; never a token'
        """
    )


def downgrade() -> None:
    """Drop the card columns and restore the old table name."""
    op.drop_column(NEW_TABLE, "last_error", schema=SCHEMA_NAME)
    op.drop_column(NEW_TABLE, "account_label", schema=SCHEMA_NAME)
    op.execute(f"ALTER POLICY {NEW_POLICY} ON {SCHEMA_NAME}.{NEW_TABLE} RENAME TO {OLD_POLICY}")
    op.execute(
        f"ALTER TABLE {SCHEMA_NAME}.{NEW_TABLE} RENAME CONSTRAINT ck_user_connections_status TO ck_plugin_connections_status"
    )
    op.execute(f"ALTER TABLE {SCHEMA_NAME}.{NEW_TABLE} RENAME CONSTRAINT pk_user_connections TO pk_plugin_connections")
    op.execute(f"ALTER TABLE {SCHEMA_NAME}.{NEW_TABLE} RENAME TO {OLD_TABLE}")
