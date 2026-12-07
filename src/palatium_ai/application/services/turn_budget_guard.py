# src/palatium_ai/application/services/turn_budget_guard.py

"""Turn-budget guard: bind the allowance once, refuse the request that would cross it.

SPEC-007 §3 splits the work in three roles, and this module is the first two:

* **counter + hard stop** — ``pre_send_gate`` is called at the single request boundary in
  ``Harness`` (before the provider is touched) and either returns the timeout cap for this
  call or raises :class:`BudgetExhaustedError`;
* **interception** — :class:`BudgetExhaustedError` is *not* wrapped into "LLM error" anywhere on
  the way out; the node runtime catches it once and the graph routes to the terminal writer.

The third role — which writer owes the answer — belongs to the graph (``writer.py``), not
here: a guard that also phrased the answer would be the second writer I11 forbids.

Three rules this module exists to keep in one place:

1. **One counter.** The meter is read from ``core/observability/turn_tokens.py`` — the same
   collector ``agent.turn.hops`` reports. Nothing here counts requests itself.
2. **One clock origin.** ``started_at_monotonic`` is the turn's hop-collector origin
   (``HopTimingCollector.started_at_monotonic``), so "time left" and ``hop_total_ms``
   cannot disagree.
3. **The row is bound late, and only once.** The ceilings live per ``TaskKind`` in
   ``policy.yaml``, which is known only after the classifier ran. Before the binding the
   guard is *inactive* (``budget is None``) — an inactive guard is reported as such, never
   guessed from the previous turn's row. Calls made before the binding still count in the
   meter, so the first bound turn sees the remainder the classifier already spent.

``enforcement`` is the rollout dial (``off | shadow | enforce``, SPEC-007 §6): ``shadow``
computes the same headroom and emits ``turn.budget.would_exhaust`` but lets the request
through, so a sprint of real turns measures the guard without touching UX. A shadow mode
without an end date is a stub — the date is written in ``docs/specs/SPEC-007`` and moving to
``enforce`` is recorded in ``tests/invariants/ratchet.json``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from time import monotonic
from typing import TYPE_CHECKING

from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.observability.turn_tokens import TurnTokenCollector, get_turn_token_collector
from palatium_ai.domain.policies.turn_budget import (
    BudgetAxis,
    BudgetExhaustedError,
    BudgetHeadroom,
    EnforcementMode,
    TurnBudget,
    TurnMeter,
    headroom,
    pre_send_decision,
    request_timeout_cap_seconds,
)

if TYPE_CHECKING:
    from palatium_ai.domain.policies.types import TaskKind

logger = get_logger(__name__)


@dataclass
class TurnBudgetSlot:
    """The turn's allowance, empty until the policy row is known (mutable by design).

    A ContextVar holding an *object* is what makes the late binding safe across the
    ``asyncio`` tasks LangGraph creates for parallel nodes: the empty slot is created before
    the graph runs, so every branch sees the same instance and the binding made in the
    classifier node is visible to the worker on the other side of an edge.
    """

    started_at_monotonic: float
    budget: TurnBudget | None = None
    #: ``off`` until ``bind`` is called: an unbound slot must not silently inherit a mode.
    enforcement: EnforcementMode = "off"
    #: The row's task kind, bound with the ceilings. It is a *log* dimension only: the
    #: shadow report cuts the traffic by intent, and a metric label that names the intent
    #: would tie the dashboard to the classifier's vocabulary (SPEC-007 §6).
    task_kind: TaskKind | None = None
    #: Axes already reported this turn — shadow would otherwise write one event per request.
    reported: set[BudgetAxis] = field(default_factory=set)

    def bind(self, budget: TurnBudget, *, enforcement: EnforcementMode, task_kind: TaskKind | None = None) -> bool:
        """Attach the row's ceilings. Idempotent: a second binding is a defect, not a rewrite.

        Returns ``True`` when this call installed the budget. A rejected rebound keeps
        the first ceilings and must not be logged as ``turn.budget.bound`` (F4).
        """
        if self.budget is not None:
            logger.error(
                "turn.budget.rebound",
                mode=enforcement,
                max_llm_calls=budget.max_llm_calls,
                previous_max_llm_calls=self.budget.max_llm_calls,
                latency_budget_ms=budget.latency_budget_ms,
                previous_latency_budget_ms=self.budget.latency_budget_ms,
            )
            return False
        self.budget = budget
        self.enforcement = enforcement
        self.task_kind = task_kind
        return True

    def raise_ceilings(self, budget: TurnBudget) -> bool:
        """Raise call/latency ceilings only (Continuity expand overlay, F4).

        Never lowers a bound ceiling and never changes ``enforcement`` / ``task_kind``.
        A slot that was never bound cannot be raised — callers bind Intent first.
        """
        if self.budget is None:
            logger.error(
                "turn.budget.raise_without_bind",
                max_llm_calls=budget.max_llm_calls,
                latency_budget_ms=budget.latency_budget_ms,
            )
            return False
        previous_calls = self.budget.max_llm_calls
        previous_latency = self.budget.latency_budget_ms
        raised_calls = max(previous_calls, budget.max_llm_calls)
        raised_latency = max(previous_latency, budget.latency_budget_ms)
        if raised_calls == previous_calls and raised_latency == previous_latency:
            return False
        self.budget = self.budget.model_copy(
            update={
                "max_llm_calls": raised_calls,
                "latency_budget_ms": raised_latency,
            }
        )
        logger.info(
            "turn.budget.raised",
            previous_max_llm_calls=previous_calls,
            max_llm_calls=raised_calls,
            previous_latency_budget_ms=previous_latency,
            latency_budget_ms=raised_latency,
            task_kind=self.task_kind,
        )
        return True

    @property
    def active(self) -> bool:
        """True when a ceiling is bound and the mode can act on it."""
        return self.budget is not None and self.enforcement != "off"


_current: ContextVar[TurnBudgetSlot | None] = ContextVar("turn_budget_slot", default=None)


@contextmanager
def turn_budget_slot(*, started_at_monotonic: float) -> Iterator[TurnBudgetSlot]:
    """Bind an empty slot for one turn; the graph fills the ceilings after classification."""
    slot = TurnBudgetSlot(started_at_monotonic=started_at_monotonic)
    token: Token[TurnBudgetSlot | None] = _current.set(slot)
    try:
        yield slot
    finally:
        _current.reset(token)


def current_turn_budget_slot() -> TurnBudgetSlot | None:
    """The slot of the active turn, if any (``None`` outside a graph run, e.g. in tests)."""
    return _current.get()


def meter_from_collector(collector: TurnTokenCollector | None) -> TurnMeter:
    """Read the *one* counter as a snapshot — no accumulation happens here.

    ``cost_usd`` sums recorded usage samples: a failed attempt has no sample, so cost is a
    lower bound while ``llm_calls`` is exact. That asymmetry is stated rather than fixed
    with an estimate — an invented price is worse than a floor (040).
    """
    if collector is None:
        return TurnMeter(llm_calls=0, cost_usd=0.0)
    return TurnMeter(
        llm_calls=collector.attempts,
        cost_usd=sum(item.cost_usd for item in collector.usages),
    )


def current_headroom(*, now: float | None = None) -> BudgetHeadroom | None:
    """Headroom of the active turn, or ``None`` when no ceiling is bound / guard is off."""
    slot = _current.get()
    if slot is None or not slot.active or slot.budget is None:
        return None
    return headroom(slot.budget, meter_from_collector(get_turn_token_collector()), now=now or monotonic())


def pre_send_gate() -> float | None:
    """May this request leave? Returns the timeout cap, or raises :class:`BudgetExhaustedError`.

    Called at the request boundary *before* the attempt is counted: an attempt that was
    never sent must not appear in ``llm_calls``. Returns ``None`` when the guard is inactive
    or when ``enforcement=shadow`` — shadow must be behaviour-neutral by construction, so it
    neither refuses nor shortens the timeout.
    """
    slot = _current.get()
    if slot is None or not slot.active or slot.budget is None:
        return None
    budget = slot.budget
    room = headroom(budget, meter_from_collector(get_turn_token_collector()), now=monotonic())
    axis = room.exhausted
    if pre_send_decision(room) == "send" or axis is None:
        return request_timeout_cap_seconds(room) if slot.enforcement == "enforce" else None

    limit, actual = _limit_and_actual(budget, room, axis)
    agent_metrics.record_turn_budget_exhausted(axis=axis, mode=slot.enforcement)
    if axis not in slot.reported:
        slot.reported.add(axis)
        logger.warning(
            "turn.budget.would_exhaust" if slot.enforcement == "shadow" else "turn.budget.exhausted",
            axis=axis,
            mode=slot.enforcement,
            task_kind=slot.task_kind,
            limit=limit,
            actual=actual,
            max_llm_calls=budget.max_llm_calls,
            elapsed_ms=room.elapsed_ms,
            latency_budget_ms=budget.latency_budget_ms,
            spent_usd=round(room.spent_usd, 6),
            max_cost_usd=budget.max_cost_usd,
        )
    if slot.enforcement == "shadow":
        return None
    raise BudgetExhaustedError(axis=axis, limit=limit, actual=actual)


def _limit_and_actual(budget: TurnBudget, room: BudgetHeadroom, axis: BudgetAxis) -> tuple[float, float]:
    """The ceiling and the measurement for one axis — what the log and the exception quote."""
    if axis == "calls":
        return float(budget.max_llm_calls), float(budget.max_llm_calls - room.calls_left)
    if axis == "latency":
        return float(budget.latency_budget_ms), float(room.elapsed_ms)
    return budget.max_cost_usd, round(room.spent_usd, 6)


__all__ = [
    "TurnBudgetSlot",
    "current_headroom",
    "current_turn_budget_slot",
    "meter_from_collector",
    "pre_send_gate",
    "turn_budget_slot",
]
