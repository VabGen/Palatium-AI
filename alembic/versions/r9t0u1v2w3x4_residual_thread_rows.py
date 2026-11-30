"""Read-only count of thread-owned memory rows with no session row (P1-1 follow-up).

Revision ID: r9t0u1v2w3x4
Revises: q7r8s9t0u1v2
Create Date: 2026-11-27 20:10:00.000000

"Clear my memories" reaches a user's chat/thread buckets through ``palatium_ai.sessions``:
the session row is the only ownership record that names a thread without reading memory
payloads. A row owned by ``thread:<id>`` whose session row is gone is therefore invisible to
every owner-scoped read, and no user action can erase it — only retention can, by
``expires_at``. Whether such rows exist, and how many, was unknown: the decision to add a
dedicated owner column (option (b)) was waiting on this number. So this function answers
exactly one question: *how many ``memory.entries`` rows are owned by a thread that has no
``sessions`` row?*

Aggregate only: a single ``bigint``, never a row, a key or a text, which is why it may run
out of band. ``SECURITY DEFINER`` is needed only to count across tenants under ``FORCE ROW
LEVEL SECURITY`` (same pattern as ``verified_reconfirm_due_count``). Unlike that function
there is no k-anonymity floor: the number counts *rows*, not people, and a residue of one
row is the case this measurement exists to find — suppressing it would hide the small leak
and publish only the large one.

Read-only by construction: no INSERT/UPDATE/DELETE, so running the report on a live cluster
cannot change retention behaviour.
"""

from __future__ import annotations

from alembic import op

revision = "r9t0u1v2w3x4"
down_revision = "q7r8s9t0u1v2"
branch_labels = None
depends_on = None

MEMORY_SCHEMA = "memory"
APP_SCHEMA = "palatium_ai"
APP_ROLE = "palatium_app"

FUNCTION = "residual_thread_row_count()"


def upgrade() -> None:
    """Create the aggregate report RPC used by ``jobs.retention``."""
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION {MEMORY_SCHEMA}.residual_thread_row_count()
        RETURNS bigint
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = {MEMORY_SCHEMA}, {APP_SCHEMA}, pg_temp
        AS $$
        DECLARE
          v_rows bigint;
        BEGIN
          -- ``substr(user_id, 8)`` strips the literal prefix ``thread:`` (7 chars).
          -- The NOT EXISTS is the definition: a bucket is residual only because no
          -- session row names it. Nothing is inferred from the string itself.
          SELECT count(*) INTO v_rows
          FROM {MEMORY_SCHEMA}.entries AS e
          WHERE e.user_id LIKE 'thread:%'
            AND NOT EXISTS (
              SELECT 1
              FROM {APP_SCHEMA}.sessions AS s
              WHERE s.thread_id = substr(e.user_id, 8)
            );
          RETURN coalesce(v_rows, 0);
        END;
        $$;
        """
    )

    op.execute(f"REVOKE ALL ON FUNCTION {MEMORY_SCHEMA}.{FUNCTION} FROM PUBLIC")
    op.execute(
        f"""
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
            GRANT EXECUTE ON FUNCTION {MEMORY_SCHEMA}.{FUNCTION} TO {APP_ROLE};
          END IF;
        END
        $$;
        """
    )
    op.execute(f"GRANT EXECUTE ON FUNCTION {MEMORY_SCHEMA}.{FUNCTION} TO CURRENT_USER")


def downgrade() -> None:
    """Drop the report RPC; no data is touched (the function reads only)."""
    op.execute(f"DROP FUNCTION IF EXISTS {MEMORY_SCHEMA}.{FUNCTION}")
