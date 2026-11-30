# tests/unit/test_retention_verified_reconfirm.py

"""The re-confirmation report is a measurement, not a retention rule (ADR 0008).

Pinned here:

* the reporter passes the *configured* ceiling, lead window and the k-anonymity floor to the
  port — a hardcoded ``365`` would silently ignore ``RETENTION_MEMORY_VERIFIED_*``;
* the gauge distinguishes "measured, nothing due" (``0``) from "never measured" (``-1``) and
  from "withheld because the cohort is too small" (count ``-1`` + suppression ``1``):
    10|  publishing a suppressed ``1`` would name a person on a small install, and publishing a
  fake ``0`` would hide a due fact from the owner;
* the report object carries the count and the window only. If it ever grows a ``keys`` or
  ``texts`` field, tenant memory content would be leaving the query — the port's whole
  contract is aggregate-only.
"""

from __future__ import annotations

from dataclasses import fields

import pytest

from palatium_ai.application.services.retention.verified_reconfirm import (
    VerifiedReconfirmReport,
    VerifiedReconfirmReporter,
)
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.policies.retention import (
    VERIFIED_RECONFIRM_MIN_COHORT,
    RetentionWindows,
)


class _FakePort:
    """Records the window it was asked about and returns a fixed count (``None`` = withheld)."""

    def __init__(self, due: int | None) -> None:
        self._due = due
        self.calls: list[tuple[int, int, int]] = []

    async def count_due(self, *, max_days: int, lead_days: int, min_cohort: int) -> int | None:
        self.calls.append((max_days, lead_days, min_cohort))
        return self._due


@pytest.mark.asyncio()
async def test_reporter_measures_with_the_configured_window() -> None:
    windows = RetentionWindows(memory_verified_max_days=365, memory_verified_lead_days=30)
    port = _FakePort(7)

    report = await VerifiedReconfirmReporter(port, windows=windows).run()

    assert report == VerifiedReconfirmReport(due=7, max_days=365, lead_days=30)
    assert port.calls == [(365, 30, VERIFIED_RECONFIRM_MIN_COHORT)]
    assert report.suppressed is False


@pytest.mark.asyncio()
async def test_a_lead_window_of_zero_means_already_past_the_ceiling() -> None:
    """``lead_days=0`` is the "who is overdue right now" question, and must reach the port."""
    windows = RetentionWindows(memory_verified_lead_days=0)
    port = _FakePort(0)

    await VerifiedReconfirmReporter(port, windows=windows).run()

    assert port.calls == [(365, 0, VERIFIED_RECONFIRM_MIN_COHORT)]


@pytest.mark.asyncio()
async def test_zero_due_is_published_and_differs_from_never_measured() -> None:
    windows = RetentionWindows(memory_verified_lead_days=30)

    await VerifiedReconfirmReporter(_FakePort(3), windows=windows).run()
    assert agent_metrics.memory_verified_reconfirm_due() == 3
    assert agent_metrics.memory_verified_reconfirm_suppressed() == 0

    await VerifiedReconfirmReporter(_FakePort(0), windows=windows).run()
    assert agent_metrics.memory_verified_reconfirm_due() == 0
    assert agent_metrics.memory_verified_reconfirm_suppressed() == 0


@pytest.mark.asyncio()
async def test_suppressed_count_is_not_published_as_a_number() -> None:
    """A withheld cohort reports ``None``: the number itself would identify a person."""
    windows = RetentionWindows(memory_verified_lead_days=30)

    report = await VerifiedReconfirmReporter(_FakePort(None), windows=windows).run()

    assert report.due is None
    assert report.suppressed is True
    assert report.min_cohort == VERIFIED_RECONFIRM_MIN_COHORT
    # Unknown, not "measured zero": the naive gauge is 0, the flag says why.
    assert agent_metrics.memory_verified_reconfirm_due() == -1
    assert agent_metrics.memory_verified_reconfirm_suppressed() == 1


def test_the_report_cannot_carry_tenant_content() -> None:
    """Aggregate-only is the port contract; a new field must be a deliberate decision."""
    assert {field.name for field in fields(VerifiedReconfirmReport)} == {
        "due",
        "max_days",
        "lead_days",
        "min_cohort",
    }
