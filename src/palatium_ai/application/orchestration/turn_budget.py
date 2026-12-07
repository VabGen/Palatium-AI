# src/palatium_ai/application/orchestration/turn_budget.py

"""SPEC-004 §8 baseline: the turn-budget table as a replayable artefact.

The spec's DoD asked for «18 реальных ходов «было → стало»», and for two waves there was
no such table — only an assertion that it could not be reconstructed without inventing
numbers. This module is the other half of that fix: a typed fixture shape, the row
mapping that turns a *reporting label* into the policy row that governs it, and the
verdict comparison. The measurements are read from ``agent.turn.hops``; the labels
(``observed_kind`` = the log's fact, ``target_intent`` = the owner's routing decision) are
never derived from each other, because "what the classifier said" and "what the turn
should be" are two different claims (SPEC-004 §8).

``target_intent`` is deliberately **not** ``TaskKind``: ``document_analysis`` and
``legal_compliance`` are a ``ResponseShape``/domain, not an intent axis (§5), yet the
owner's budget table states their numbers. Resolving them to the row carrying those
numbers (rather than adding two intents) keeps one closed list and one table.
"""

from __future__ import annotations

import json

from collections.abc import Mapping
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator

from palatium_ai.application.orchestration import policy
from palatium_ai.application.orchestration.policy import TurnPolicy
from palatium_ai.application.services.turn_budget_guard import current_turn_budget_slot
from palatium_ai.core.logging import get_logger
from palatium_ai.domain.policies.turn_budget import (
    BUDGET_AXES,
    BudgetAxis,
    EnforcementMode,
    TurnBudget,
    TurnBudgetCeilings,
    TurnBudgetVerdict,
    judge_turn,
)
from palatium_ai.domain.policies.types import TaskKind

logger = get_logger(__name__)

#: Labels of the §8 table. A reporting axis only — never routed on, never a classifier
#: output. Closed set: a label without a row is a number nobody owns.
ReportTarget = Literal[
    "social_conversation",
    "identity_question",
    "capability_discovery",
    "clarification_needed",
    "response_formatting",
    "knowledge_request",
    "document_analysis",
    "legal_compliance",
]

#: Which policy row a reporting label resolves to. The two non-TaskKind labels use the row
#: whose numbers the owner's table declares (§10 п.4): document = knowledge (6 / 25 s,
#: raised to ``grounding=required`` by the overlay), legal = multi-step (8 / 30 s).
TARGET_INTENT_ROWS: dict[ReportTarget, TaskKind] = {
    "social_conversation": "social_conversation",
    "identity_question": "identity_question",
    "capability_discovery": "capability_discovery",
    "clarification_needed": "clarification_needed",
    "response_formatting": "response_formatting",
    "knowledge_request": "knowledge_request",
    "document_analysis": "knowledge_request",
    "legal_compliance": "multi_step_workflow",
}


class TurnHopMeta(BaseModel):
    """Provenance of a snapshot — without it a fixture is an anonymous table."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source: str = Field(min_length=1)
    date: str = Field(min_length=1)
    #: Which axis the ``calls`` column holds, pinned *inside the artefact* — a snapshot
    #: measured on another unit cannot be compared with these ceilings, so it must not
    #: load silently. Pre-fix logs counted **successful** calls only; the meter now counts
    #: every request, so a post-guard snapshot is ``all_llm_calls`` (§10 п.4, SPEC-004 §8).
    unit: Literal["successful_calls", "all_llm_calls"]
    #: Required sentence saying how the column was measured. Without it two snapshots with
    #: the same ``unit`` could still disagree, and the "before → after" table would compare
    #: incomparable numbers.
    unit_note: str = Field(min_length=1)
    #: A snapshot that was not scrubbed (ids, transcripts) must not become a fixture:
    #: 040 forbids carrying unlisted fields into artefacts, so this is a hard ``True``.
    scrubbed: Literal[True]
    baseline: str = Field(min_length=1)
    #: Ceilings **in force when this snapshot's ``fail`` column was recorded**, pinned
    #: inside the artefact. A pre-fix measurement is history: the fix's own table edit
    #: (ADR 0020 raised ``social_conversation.max_llm_calls`` 1 → 2) must not silently
    #: re-judge turns that were over the ceilings of their day — otherwise the "before"
    #: half of the §8 comparison is rewritten by the "after" half and the table becomes
    #: an opinion again. A **post-fix** snapshot omits this map and is judged by the
    #: shipped table, which is the tripwire that a table edit changed a fresh verdict.
    ceilings: dict[ReportTarget, TurnBudgetCeilings] | None = None


class TurnHopCase(BaseModel):
    """One measured turn: the log's facts plus the owner's target label."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    case_id: str = Field(min_length=1)
    #: What the log says the turn was — a fact, not a decision.
    observed_kind: TaskKind
    #: What the turn *should* be routed as (owner's decision, §10 п.4).
    target_intent: ReportTarget
    #: ``hop_total_ms`` — the quantity the SLO measures (§5).
    ms: int = Field(ge=0)
    #: The count column; its meaning is pinned by ``meta.unit``. Pre-fix: ``llm_calls``
    #: as the old meter logged it (successful calls). Post-guard: every request.
    calls: int = Field(ge=0)
    usd: float = Field(ge=0.0)
    #: Expected baseline verdict, canonical order. A case whose verdict differs is a
    #: finding, not a formatting detail — the test compares the tuple exactly.
    fail: tuple[BudgetAxis, ...] = ()

    @model_validator(mode="after")
    def _fail_is_canonical(self) -> TurnHopCase:
        if len(set(self.fail)) != len(self.fail):
            msg = f"{self.case_id}: duplicated axis in fail {self.fail}"
            raise ValueError(msg)
        ordered = tuple(axis for axis in BUDGET_AXES if axis in self.fail)
        if ordered != self.fail:
            msg = f"{self.case_id}: fail must be in {BUDGET_AXES} order, got {self.fail}"
            raise ValueError(msg)
        return self


class TurnHopFixture(BaseModel):
    """A scrubbed ``agent.turn.hops`` snapshot."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    meta: TurnHopMeta
    cases: tuple[TurnHopCase, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _pinned_ceilings_cover_every_label(self) -> TurnHopFixture:
        """A pinned map with a hole would judge one row by history and another by today."""
        pinned = self.meta.ceilings
        if pinned is None:
            return self
        used = {case.target_intent for case in self.cases}
        missing = sorted(used - set(pinned))
        if missing:
            msg = f"meta.ceilings does not pin {missing}: a partly pinned snapshot mixes two tables"
            raise ValueError(msg)
        return self


class EvaluatedCase(BaseModel):
    """One case + the verdict the current table gives it."""

    case_id: str
    target_intent: ReportTarget
    verdict: TurnBudgetVerdict
    #: ``verdict.failed == case.fail`` — false means the table moved under the snapshot.
    matches: bool


class TurnHopSummary(BaseModel):
    """Aggregates for the report the exporter prints and the gate asserts."""

    total: int = Field(ge=0)
    passed: int = Field(ge=0)
    failed: int = Field(ge=0)
    failed_by_axis: dict[BudgetAxis, int]
    mismatched: tuple[str, ...] = ()


def ceilings_for(target: ReportTarget) -> TurnBudgetCeilings:
    """The three ceilings a reporting label is judged by (row + global cost budget)."""
    table = policy.shipped_policy()
    row = table.intents[TARGET_INTENT_ROWS[target]]
    return TurnBudgetCeilings(
        max_llm_calls=row.max_llm_calls,
        latency_budget_ms=row.latency_budget_ms,
        max_cost_usd=table.budgets.max_cost_usd_per_turn,
    )


# --------------------------------------------------------------------------------------
# SPEC-007: the same row, bound to a live turn instead of replayed from a snapshot.
# --------------------------------------------------------------------------------------


def build_turn_budget(row: TurnPolicy, *, turn_started_at: float) -> TurnBudget:
    """One policy row + the turn's clock origin → the allowance the guard enforces.

    ``turn_started_at`` is passed in rather than read here: the origin belongs to the turn
    (``HopTimingCollector.started_at_monotonic``), and a module that called ``monotonic()``
    itself would be a second clock (SPEC-007 §3 п.2).
    """
    return TurnBudget(
        max_llm_calls=row.max_llm_calls,
        latency_budget_ms=row.latency_budget_ms,
        max_cost_usd=policy.shipped_policy().budgets.max_cost_usd_per_turn,
        started_at_monotonic=turn_started_at,
    )


def enforcement_mode() -> EnforcementMode:
    """``budgets.enforcement`` as shipped — the rollout dial of SPEC-007 §6."""
    return policy.shipped_policy().budgets.enforcement


def bind_current_turn_budget(row: TurnPolicy, *, task_kind: TaskKind) -> bool:
    """Bind the row to the active turn's slot once the classifier knows the task kind.

    ``task_kind`` travels with the ceilings because the shadow report cuts the traffic by
    intent; it is a log dimension, not a second source of routing (the row already is).

    Returns ``False`` outside a graph run (unit tests, scripts) instead of raising: the
    guard is an optimisation of the *turn*, and a caller without a turn has nothing to bound.
    A rejected rebound also returns ``False`` and must not emit ``turn.budget.bound`` (F4).
    """
    slot = current_turn_budget_slot()
    if slot is None:
        return False
    mode = enforcement_mode()
    bound = slot.bind(
        build_turn_budget(row, turn_started_at=slot.started_at_monotonic),
        enforcement=mode,
        task_kind=task_kind,
    )
    if not bound:
        return False
    logger.debug(
        "turn.budget.bound",
        mode=mode,
        task_kind=task_kind,
        max_llm_calls=row.max_llm_calls,
        latency_budget_ms=row.latency_budget_ms,
        writer=row.writer,
        budget_exhausted_writer=row.budget_exhausted_writer,
    )
    return True


def raise_current_turn_budget(row: TurnPolicy) -> bool:
    """Raise call/latency ceilings for a Continuity transformation overlay (F4).

    Intent already bound the base row; expand repair needs a higher ceiling without
    pretending to be a second ``bind`` (that path only logs ``rebound`` and keeps the
    first numbers — the alive log looked like 4→6 while the slot never moved).
    """
    slot = current_turn_budget_slot()
    if slot is None:
        return False
    return slot.raise_ceilings(build_turn_budget(row, turn_started_at=slot.started_at_monotonic))


def judge_case(case: TurnHopCase, *, ceilings: TurnBudgetCeilings | None = None) -> TurnBudgetVerdict:
    """Replay one measured turn against the ceilings that own its verdict.

    ``ceilings`` defaults to the shipped table — correct for a fresh snapshot. A pre-fix
    artefact passes the ceilings pinned in its own ``meta`` (§8: history is judged by the
    table it was measured against).
    """
    return judge_turn(
        ceilings if ceilings is not None else ceilings_for(case.target_intent),
        llm_calls=case.calls,
        total_ms=case.ms,
        cost_usd=case.usd,
    )


def evaluate_cases(
    cases: tuple[TurnHopCase, ...],
    *,
    ceilings: Mapping[ReportTarget, TurnBudgetCeilings] | None = None,
) -> tuple[EvaluatedCase, ...]:
    """Verdict per case, with the snapshot's expectation checked on the spot."""
    evaluated: list[EvaluatedCase] = []
    for case in cases:
        pinned = None if ceilings is None else ceilings[case.target_intent]
        verdict = judge_case(case, ceilings=pinned)
        evaluated.append(
            EvaluatedCase(
                case_id=case.case_id,
                target_intent=case.target_intent,
                verdict=verdict,
                matches=verdict.failed == case.fail,
            )
        )
    return tuple(evaluated)


def evaluate_fixture(fixture: TurnHopFixture) -> tuple[EvaluatedCase, ...]:
    """Judge a snapshot by the ceilings it pins, or by the shipped table when it pins none."""
    return evaluate_cases(fixture.cases, ceilings=fixture.meta.ceilings)


def summarize(evaluated: tuple[EvaluatedCase, ...]) -> TurnHopSummary:
    """Pass/fail counts and per-axis failures — one spelling for script and gate."""
    failed_by_axis: dict[BudgetAxis, int] = {axis: 0 for axis in BUDGET_AXES}
    for item in evaluated:
        for axis in item.verdict.failed:
            failed_by_axis[axis] += 1
    passed = sum(1 for item in evaluated if item.verdict.passed)
    return TurnHopSummary(
        total=len(evaluated),
        passed=passed,
        failed=len(evaluated) - passed,
        failed_by_axis=failed_by_axis,
        mismatched=tuple(item.case_id for item in evaluated if not item.matches),
    )


def load_turn_hop_fixture(path: Path) -> TurnHopFixture:
    """Parse a snapshot; a malformed or unscrubbed artefact is a hard error."""
    try:
        raw: object = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        msg = f"turn-hop snapshot {path} is unreadable: {exc}"
        raise ValueError(msg) from exc
    except json.JSONDecodeError as exc:
        msg = f"turn-hop snapshot {path} is not JSON: {exc}"
        raise ValueError(msg) from exc
    return TurnHopFixture.model_validate(raw)


def report_lines(fixture: TurnHopFixture) -> list[str]:
    """Human-readable report: one line per case, then the summary (no ids, no transcripts)."""
    evaluated = evaluate_fixture(fixture)
    summary = summarize(evaluated)
    judge = "pinned" if fixture.meta.ceilings is not None else "shipped"
    lines: list[str] = [f"judged_by={judge}_ceilings"]
    for item in evaluated:
        verdict = "PASS" if item.verdict.passed else "FAIL " + ",".join(item.verdict.failed)
        drift = "" if item.matches else "  <-- differs from the snapshot"
        lines.append(f"{item.case_id:<14} {item.target_intent:<22} {verdict:<17}{drift}")
    lines.append(
        f"total={summary.total} passed={summary.passed} failed={summary.failed} "
        f"by_axis={summary.failed_by_axis} mismatched={list(summary.mismatched)}"
    )
    return lines


def target_intents() -> tuple[ReportTarget, ...]:
    """Runtime view of the closed label set (a new label must add a row)."""
    return get_args(ReportTarget)


__all__ = [
    "TARGET_INTENT_ROWS",
    "EvaluatedCase",
    "ReportTarget",
    "TurnHopCase",
    "TurnHopFixture",
    "TurnHopMeta",
    "TurnHopSummary",
    "bind_current_turn_budget",
    "build_turn_budget",
    "ceilings_for",
    "enforcement_mode",
    "evaluate_cases",
    "evaluate_fixture",
    "judge_case",
    "load_turn_hop_fixture",
    "raise_current_turn_budget",
    "report_lines",
    "summarize",
    "target_intents",
]
