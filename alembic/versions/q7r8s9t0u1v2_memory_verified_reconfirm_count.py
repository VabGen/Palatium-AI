"""Read-only count of verified facts whose verification period is ending (ADR 0008).

Revision ID: q7r8s9t0u1v2
Revises: p6q7r8s9t0u1
Create Date: 2026-11-26 19:40:00.000000

The 365-day ceiling is enforced at write time: a re-save past it demotes the row to
``inferred``. Nothing tells the person that the fact they confirmed is about to stop being
trusted, and nothing tells ops how many such facts exist. Before building a re-confirmation
card (which is a UX/ADR decision, not an engineering one) the number has to be measurable,
so this function answers exactly one question: *how many verified facts reach their ceiling
within ``p_lead_days``?*

Aggregate only: the function returns a single ``bigint``, never a row, a key or a text. That
is why it may run out of band — the report cannot leak a tenant's memory content, and
``SECURITY DEFINER`` is needed only to count across tenants under ``FORCE ROW LEVEL
SECURITY`` (same pattern as ``promotion_owner_ids`` / ``corroboration_owner_ids``).

A cross-tenant count is still a disclosure when it is tiny: on a two-user install "1 fact is
due" names one person to whoever can read the metric. The third argument is the k-anonymity
floor — a non-zero count below it is returned as ``NULL`` ("too few to publish"), which is
deliberately distinct from ``0`` ("measured, nothing due"). The threshold lives in
``VERIFIED_RECONFIRM_MIN_COHORT`` (domain policy), not in an env key.

Anchor precedence mirrors ``RetentionPolicy.verified_anchor``: ``value->>'verified_at'`` when
it parses as an ISO-8601 instant, else ``created_at``. A missing or unreadable anchor falls
back to ``created_at``, which can only make the count *earlier* — never later, so the report
errs toward "due", never toward silently trusting longer.

Legacy rows: a row with no ``trust`` axis is ``inferred`` (ADR 0008), so it is not counted —
the ceiling only binds what a human confirmed.
"""

from __future__ import annotations

from alembic import op

revision = "q7r8s9t0u1v2"
down_revision = "p6q7r8s9t0u1"
branch_labels = None
depends_on = None

MEMORY_SCHEMA = "memory"
APP_ROLE = "palatium_app"

FUNCTION = "verified_reconfirm_due_count(integer, integer, integer)"


def upgrade() -> None:
    """Create the aggregate report RPC used by ``jobs.retention``."""
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION {MEMORY_SCHEMA}.verified_reconfirm_due_count(
          p_max_days integer,
          p_lead_days integer,
          p_min_cohort integer DEFAULT 5
        ) RETURNS bigint
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = {MEMORY_SCHEMA}, pg_temp
        AS $$
        DECLARE
          v_due bigint;
        BEGIN
          IF p_max_days < 1 OR p_lead_days < 0 OR p_min_cohort < 1 THEN
            RAISE EXCEPTION 'verified_reconfirm_due_count: invalid arguments';
          END IF;
          SELECT count(*) INTO v_due
          FROM {MEMORY_SCHEMA}.entries AS e
          WHERE (e.expires_at IS NULL OR e.expires_at > now())
            AND e.user_id NOT LIKE 'thread:%'
            AND e.user_id NOT LIKE 'org:%'
            AND e.user_id <> 'system'
            -- Missing trust defaults to inferred (ADR 0008 legacy): a guess has no period.
            AND coalesce(e.value->>'trust', 'inferred') = 'verified'
            AND coalesce(
                  CASE
                    WHEN e.value->>'verified_at' ~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}T'
                      THEN (e.value->>'verified_at')::timestamptz
                  END,
                  e.created_at
                ) + make_interval(days => p_max_days)
                <= now() + make_interval(days => p_lead_days);
          -- k-anonymity: a non-zero cohort below the floor would name a person.
          IF v_due > 0 AND v_due < p_min_cohort THEN
            RETURN NULL;
          END IF;
          RETURN v_due;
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
