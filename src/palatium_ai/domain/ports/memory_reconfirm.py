# src/palatium_ai/domain/ports/memory_reconfirm.py

"""Read-only port for the verified-fact re-confirmation report (ADR 0008).

The re-confirmation UX does not exist yet: what exists is a ceiling, and a question the
owner cannot answer without a number ("how many confirmed facts are about to stop being
trusted?"). This port is that number and nothing else — a count, no rows, no keys, no text —
so it can run out of band without widening what a job may read.

The count is cross-tenant, so a very small number is itself a disclosure: with 2 users, "1
fact is due" names one person to whoever reads the dashboard. Implementations therefore
report ``None`` for a suppressed cohort (``0 < count < min_cohort``) — "too few to publish",
which is a different state from "measured, nothing due" (``0``).
"""

from __future__ import annotations

from typing import Protocol

from palatium_ai.domain.policies.retention import VERIFIED_RECONFIRM_MIN_COHORT

__all__ = ["VerifiedReconfirmPort"]


class VerifiedReconfirmPort(Protocol):
    """Aggregate count of verified facts reaching their ceiling within a lead window."""

    async def count_due(
        self,
        *,
        max_days: int,
        lead_days: int,
        min_cohort: int = VERIFIED_RECONFIRM_MIN_COHORT,
    ) -> int | None:
        """Return how many verified facts end their period within ``lead_days``.

        ``max_days`` is the ceiling of one verification period and ``lead_days`` the report
        window before it; ``lead_days=0`` therefore means "already past the ceiling". A
        non-zero count below ``min_cohort`` is suppressed and reported as ``None``.

        The count is aggregate by contract — an implementation that returns anything about a
        specific row or key violates the port.
        """
        ...
