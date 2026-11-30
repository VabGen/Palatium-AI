# src/palatium_ai/domain/policies/turn_budget.py

"""Turn budget verdict (SPEC-004 §8/§10 п.4) — a measurement against a policy row.

Pure: no clock, no file, no graph state. The caller owns the row (``policy.turn_policy``)
and the measurement (the ``agent.turn.hops`` event) and asks one question: which ceilings
did this turn cross? Keeping the comparison here is what stops the baseline report, the
gate and the SLO table from disagreeing about what "over budget" means — the failure this
spec exists to remove (§1).

SPEC-007 adds the *pre-send* half of the same arithmetic: ``headroom`` /
``pre_send_decision`` / ``request_timeout_cap_seconds`` answer "may this request leave?"
against the very ceilings ``judge_turn`` grades afterwards. Both halves live in this file
on purpose — a guard with its own copy of the numbers would re-open the same disagreement
one layer earlier (050).

Two properties are deliberate:

* **The unit is the whole turn** (§10 п.4, вариант (b)): ``llm_calls`` is every chat
  request, classifier and retries included, because that is what the user waits for and
  pays for. ``embedding_calls`` lives in the same event but is *not* part of this count.
* **The boundary is strict.** A turn exactly at its ceiling is inside the budget; the
  logged baseline agrees (``hop_total_ms=7501 > 7500`` was flagged, ``25202 > 25000`` was
  flagged). A ``>=`` here would turn every compliant turn into an alert.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

#: Axes a turn is measured on, in the order the report prints them. Closed set (010): the
#: three are the ones the policy table states a number for, so a fourth would be a ceiling
#: nobody declared.
BudgetAxis = Literal["calls", "latency", "cost"]

#: How the guard may act on a verdict (SPEC-007 §6). ``shadow`` computes and logs, never
#: stops; ``enforce`` stops the request. ``off`` does not even bind a budget.
EnforcementMode = Literal["off", "shadow", "enforce"]

#: Result of the single pre-send question the harness asks: may this request leave?
SendDecision = Literal["send", "exhausted"]

BUDGET_AXES: Final[tuple[BudgetAxis, ...]] = ("calls", "latency", "cost")


class TurnBudgetCeilings(BaseModel):
    """The three numbers one policy row allows for a turn."""

    model_config = ConfigDict(frozen=True)

    max_llm_calls: int = Field(ge=0)
    #: Compared with ``hop_total_ms`` — the wall clock spent inside graph nodes (SPEC-004
    #: §5). ``hop_wall_over_budget`` is not this quantity: it means "slow because of I/O",
    #: not "over the agent budget".
    latency_budget_ms: int = Field(gt=0)
    max_cost_usd: float = Field(gt=0.0)


class TurnBudgetVerdict(BaseModel):
    """Which ceilings the turn crossed, plus the numbers it was judged on."""

    model_config = ConfigDict(frozen=True)

    passed: bool
    #: Crossed axes in ``BUDGET_AXES`` order; empty when the turn is inside every ceiling.
    failed: tuple[BudgetAxis, ...] = ()
    llm_calls: int = Field(ge=0)
    total_ms: int = Field(ge=0)
    cost_usd: float = Field(ge=0.0)


def judge_turn(
    ceilings: TurnBudgetCeilings,
    *,
    llm_calls: int,
    total_ms: int,
    cost_usd: float,
) -> TurnBudgetVerdict:
    """Compare one measured turn with its row's ceilings (strictly greater = crossed)."""
    crossed: set[BudgetAxis] = set()
    if llm_calls > ceilings.max_llm_calls:
        crossed.add("calls")
    if total_ms > ceilings.latency_budget_ms:
        crossed.add("latency")
    if cost_usd > ceilings.max_cost_usd:
        crossed.add("cost")
    # Comprehension with an explicit annotation (not a bare one): the target keeps the
    # ``BudgetAxis`` literal type, so the verdict's ``failed`` is typed, not ``str``.
    failed_list: list[BudgetAxis] = [axis for axis in BUDGET_AXES if axis in crossed]
    return TurnBudgetVerdict(
        passed=not failed_list,
        failed=tuple(failed_list),
        llm_calls=llm_calls,
        total_ms=total_ms,
        cost_usd=cost_usd,
    )


# --------------------------------------------------------------------------------------
# SPEC-007: the same ceilings, asked *before* the request instead of after the turn.
# --------------------------------------------------------------------------------------


class TurnBudget(BaseModel):
    """One turn's allowance, bound the moment the policy row is known (SPEC-007 §3).

    ``started_at_monotonic`` is not a second clock: it is the instant the turn's hop
    collection started, i.e. the same origin the logged ``hop_total_ms`` is summed from.
    Two origins would let the guard and the SLO disagree about how much time is left —
    the defect variant (a) of SPEC-004 §8 was exactly that (050).
    """

    model_config = ConfigDict(frozen=True)

    max_llm_calls: int = Field(ge=0)
    latency_budget_ms: int = Field(gt=0)
    max_cost_usd: float = Field(gt=0.0)
    started_at_monotonic: float = Field(ge=0.0)


class TurnMeter(BaseModel):
    """What the turn has already spent — read from the *one* collector, never counted again.

    ``llm_calls`` is ``TurnTokenCollector.attempts`` (every request that left the process,
    failed ones included) and ``cost_usd`` is the sum of the recorded usage samples. A guard
    with its own counter would drift from ``agent.turn.hops`` by construction (050).
    """

    model_config = ConfigDict(frozen=True)

    llm_calls: int = Field(ge=0)
    cost_usd: float = Field(ge=0.0)


class BudgetHeadroom(BaseModel):
    """What is left on each axis; ``exhausted`` names the first axis that allows no more.

    The three ``*_left`` fields may go negative: a value is reported as measured, not
    clamped, so a log line can say *how far* over the wall the turn already is.
    """

    model_config = ConfigDict(frozen=True)

    calls_left: int
    latency_ms_left: int
    cost_usd_left: float
    elapsed_ms: int = Field(ge=0)
    spent_usd: float = Field(ge=0.0)
    exhausted: BudgetAxis | None = None


class BudgetExhaustedError(Exception):
    """The turn may not start another model request (SPEC-007 §3).

    **Non-retryable on purpose**: a retry would spend the budget that is already gone, so
    the exception is excluded from every backoff path (``is_transient_llm_error``, the
    stream loop, the agent ``except Exception`` handlers). It is caught once — at the node
    runtime — and turned into a terminal answer, never into "LLM error, try again".

    The type is spelled ``BudgetExhaustedError`` here and everywhere else: one name for one
    entity (050). The spec used an ``Error``-suffixed name too, so no alias exists to drift.
    """

    def __init__(self, *, axis: BudgetAxis, limit: float, actual: float) -> None:
        self.axis = axis
        self.limit = limit
        self.actual = actual
        super().__init__(f"turn budget exhausted on {axis}: limit={limit:g} actual={actual:g}")


def _first_exhausted_axis(remaining: Mapping[BudgetAxis, float]) -> BudgetAxis | None:
    """First axis with no room left, in ``BUDGET_AXES`` order (``None`` = room everywhere).

    A plain loop, not ``next(...)``: the return type is then the declared ``BudgetAxis``
    literal rather than whatever the generator expression infers, and the order the report
    prints is the same order this wall is found in.
    """
    for axis in BUDGET_AXES:
        if remaining[axis] <= 0:
            return axis
    return None


def headroom(budget: TurnBudget, meter: TurnMeter, *, now: float) -> BudgetHeadroom:
    """Remaining allowance on all three axes, measured from the turn's own clock origin.

    The boundary is the one ``judge_turn`` uses, shifted by one request: a turn that has
    spent exactly its ceiling has ``0`` calls left, and the *next* request is the one that
    would cross it. So "no more" is ``<= 0`` here, while the post-turn verdict says
    ``> ceiling``. Both describe the same wall from different sides.
    """
    elapsed_ms = max(0, int((now - budget.started_at_monotonic) * 1000))
    calls_left = budget.max_llm_calls - meter.llm_calls
    latency_ms_left = budget.latency_budget_ms - elapsed_ms
    cost_usd_left = budget.max_cost_usd - meter.cost_usd
    remaining: dict[BudgetAxis, float] = {
        "calls": float(calls_left),
        "latency": float(latency_ms_left),
        "cost": cost_usd_left,
    }
    exhausted = _first_exhausted_axis(remaining)
    return BudgetHeadroom(
        calls_left=calls_left,
        latency_ms_left=latency_ms_left,
        cost_usd_left=cost_usd_left,
        elapsed_ms=elapsed_ms,
        spent_usd=meter.cost_usd,
        exhausted=exhausted,
    )


def pre_send_decision(room: BudgetHeadroom) -> SendDecision:
    """One question at the request boundary: send, or stop (SPEC-007 §3 п.3)."""
    return "exhausted" if room.exhausted is not None else "send"


def request_timeout_cap_seconds(room: BudgetHeadroom) -> float:
    """Cap for this request's timeout so one call cannot cross the wall by itself.

    Returns the remaining seconds, ``0.0`` when the wall is already reached. The caller
    takes ``min(per_call_timeout, cap)``; the guard does not know the per-call ceiling, and
    a request with a zero cap is never sent (``pre_send_decision`` already said stop).
    """
    return max(0.0, room.latency_ms_left / 1000.0)


__all__ = [
    "BUDGET_AXES",
    "BudgetAxis",
    "BudgetExhaustedError",
    "BudgetHeadroom",
    "EnforcementMode",
    "SendDecision",
    "TurnBudget",
    "TurnBudgetCeilings",
    "TurnBudgetVerdict",
    "TurnMeter",
    "headroom",
    "judge_turn",
    "pre_send_decision",
    "request_timeout_cap_seconds",
]
