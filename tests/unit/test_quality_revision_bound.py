"""The revision bound is one number, and the policy knob now owns it (MASTER_PLAN §3.2.7 п.9).

``budgets.max_revisions: 1`` used to be declared, shipped and read by nothing: the loop was
bounded by ``MAX_QUALITY_REVISIONS`` (default 2), so an operator lowering the policy number
changed nothing, and a single revision already pushed ``tool_execution`` (``max_llm_calls`` was
``4``) two calls past its row. The owner's decision (2026-11-26) is *make the regulator live*:

* the policy value governs — ``0`` stops the loop, because that is what the file says;
* the environment value stays the deployed ceiling (ADR 0009) — a data file cannot raise it,
  and the two numbers cannot disagree again;
* both call sites (the graph route and the HITL resume path) read the same accessor, so the
  limit cannot fork.

The tests patch ``policy.shipped_policy`` in the module the accessor reads, which is why the
accessor resolves it at call time: a name bound at import would keep returning the old table
and the patched case would pass for the wrong reason (the formatter-temperature probe had
exactly that defect live on 2026-11-26).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from palatium_ai.application.orchestration import policy
from palatium_ai.application.orchestration.policy import PolicyTable, TurnBudgets
from palatium_ai.application.services.intent_hitl_flow import max_quality_revisions
from palatium_ai.core.config.settings import get_settings

if TYPE_CHECKING:
    import pytest


def _with_revisions(value: int) -> PolicyTable:
    """The shipped table with only ``budgets.max_revisions`` replaced (everything else real)."""
    table = policy.shipped_policy()
    budgets = TurnBudgets.model_validate({**table.budgets.model_dump(), "max_revisions": value})
    return table.model_copy(update={"budgets": budgets})


def _ceiling() -> int:
    return get_settings().observability.max_quality_revisions


def test_the_shipped_policy_value_is_the_effective_bound_when_it_is_lower() -> None:
    """1 against a ceiling of 2: the file wins, which is the whole point of the fix."""
    assert _ceiling() >= 1, "the deployed ceiling must afford at least the shipped revision"
    assert policy.shipped_policy().budgets.max_revisions == 1
    assert max_quality_revisions() == 1


def test_the_environment_value_is_a_ceiling_a_data_file_cannot_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A policy asking for more revisions than the deployment allows is clamped, not obeyed."""
    patched = _with_revisions(_ceiling() + 5)
    monkeypatch.setattr(policy, "shipped_policy", lambda: patched)
    assert max_quality_revisions() == _ceiling(), "the policy value must not exceed the deployed MAX_QUALITY_REVISIONS ceiling"


def test_zero_in_the_policy_stops_the_loop_although_the_ceiling_allows_two(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The operator's «stop the revision loop» now actually stops it (it did not before)."""
    patched = _with_revisions(0)
    monkeypatch.setattr(policy, "shipped_policy", lambda: patched)
    assert max_quality_revisions() == 0


def test_the_accessor_reads_the_table_at_call_time_not_at_import_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A patched table must reach the accessor; a bound import would answer with the old one."""
    before = max_quality_revisions()
    patched = _with_revisions(0)
    monkeypatch.setattr(policy, "shipped_policy", lambda: patched)
    assert max_quality_revisions() == 0, (
        "the accessor resolved `shipped_policy` at import time — the knob would be live only "
        "until the first reload, and this test would pass for the wrong reason"
    )
    monkeypatch.undo()
    assert max_quality_revisions() == before


def test_no_third_number_survives_as_a_module_constant() -> None:
    """The old ``_MAX_QUALITY_REVISIONS = 2`` alias is gone: 1 bound, 1 constant, 0 copies.

    It held ``2`` while the effective bound became ``1`` and nothing read it — the same
    «declared, shipped, ignored» shape as ``budgets.max_revisions`` itself. If a future change
    wants a constant again, it must be the only reading of the bound, not a second one.
    """
    from palatium_ai.application.services import intent_hitl_flow, intent_service

    assert not hasattr(intent_hitl_flow, "_MAX_QUALITY_REVISIONS"), (
        "the dead `_MAX_QUALITY_REVISIONS` alias is back; the bound is `max_quality_revisions()`"
    )
    assert "_MAX_QUALITY_REVISIONS" not in intent_service.__all__, "`intent_service` re-exports a constant that no longer exists"
