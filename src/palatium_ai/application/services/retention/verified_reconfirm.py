# src/palatium_ai/application/services/retention/verified_reconfirm.py

"""Report how many confirmed facts are nearing their ceiling (ADR 0008, memory-max-pro §16).

The ceiling itself is enforced where it must be — in the write path, which demotes the row to
``inferred`` once the period is over. What was missing is *visibility*: a person cannot be
warned, and the owner cannot decide whether a re-confirmation card is worth building, without
knowing the size of the population. This service produces that number on the retention job's
cadence and publishes it as a gauge.

Deliberately not a gate and not a notice:

* it does not extend a deadline, demote or delete anything — a report that mutates is a
  retention rule pretending to be a metric;
* it does not render a user-visible line: that surface is owned by the trust-notice catalog
  (ADR 0022/0023, I21) and adding a sentence there without an ADR would be a second owner of
  the same guarantee. The number comes first; the UX decides itself later.

Two states are distinct on purpose: ``0`` means "measured, nothing is due"; ``None`` means
"the cohort is below the k-anonymity floor, so the number is withheld". Publishing ``0`` for a
suppressed cohort would be a lie the dashboard cannot detect, and publishing the real ``1``
would name a person on a one-user install (memory-max-pro §18). Nothing tenant-specific
leaves this service: the port returns a count (or ``None``) by contract, so the log line can
only carry ``due``/``max_days``/``lead_days``/``min_cohort``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.policies.retention import (
    DEFAULT_RETENTION_WINDOWS,
    VERIFIED_RECONFIRM_MIN_COHORT,
)

if TYPE_CHECKING:
    from palatium_ai.domain.policies.retention import RetentionWindows
    from palatium_ai.domain.ports.memory_reconfirm import VerifiedReconfirmPort

__all__ = ["VerifiedReconfirmReport", "VerifiedReconfirmReporter"]

logger = get_logger(__name__)


@dataclass(frozen=True)
class VerifiedReconfirmReport:
    """Outcome of one report run: the count and the window it was measured with."""

    due: int | None
    max_days: int
    lead_days: int
    min_cohort: int = VERIFIED_RECONFIRM_MIN_COHORT

    @property
    def suppressed(self) -> bool:
        """True when the database withheld a non-zero cohort below ``min_cohort``."""
        return self.due is None


class VerifiedReconfirmReporter:
    """Count verified facts nearing their ceiling and publish the gauge."""

    def __init__(
        self,
        port: VerifiedReconfirmPort,
        *,
        windows: RetentionWindows = DEFAULT_RETENTION_WINDOWS,
        min_cohort: int = VERIFIED_RECONFIRM_MIN_COHORT,
    ) -> None:
        self._port = port
        self._windows = windows
        self._min_cohort = min_cohort

    async def run(self) -> VerifiedReconfirmReport:
        """Measure once; never raises on a zero and never touches a row."""
        max_days = self._windows.memory_verified_max_days
        lead_days = self._windows.memory_verified_lead_days
        due = await self._port.count_due(
            max_days=max_days,
            lead_days=lead_days,
            min_cohort=self._min_cohort,
        )
        report = VerifiedReconfirmReport(
            due=due,
            max_days=max_days,
            lead_days=lead_days,
            min_cohort=self._min_cohort,
        )
        if due is None:
            agent_metrics.record_memory_verified_reconfirm_suppressed()
            logger.info(
                "memory.verified_reconfirm_suppressed",
                max_days=max_days,
                lead_days=lead_days,
                min_cohort=self._min_cohort,
            )
            return report
        agent_metrics.record_memory_verified_reconfirm_due(due=due)
        logger.info(
            "memory.verified_reconfirm_due",
            due=due,
            max_days=max_days,
            lead_days=lead_days,
            min_cohort=self._min_cohort,
        )
        return report
