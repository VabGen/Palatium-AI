# src/palatium_ai/application/orchestration/policy.py

"""Turn policy table: one place that says route, writer, grounding, tier and budget.

Before this module the policy was spread across ``nodes.py`` and ``selectors.py``, so a
required-grounding turn could be routed through ``reason_only`` and the Formatter could
write prose for a document — both invariant violations that only showed up at runtime.
The table is loaded and validated **at startup**: a configuration that contradicts I2 or
I11 is a boot error, not a surprising answer (035/055).

This module owns the contract (table + fail-fast) **and** the reads the graph uses:
``selectors``/``writer`` ask for a row instead of branching on a task-kind literal, and
``grounding_floor`` is the overlay applied to a live turn. Adding a route is a YAML edit
reviewed in one place; ``validate_policy`` makes a row that contradicts I2/I8/I11 a boot
error before any turn runs.
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from itertools import pairwise
from pathlib import Path
from typing import Any, get_args

import yaml

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from palatium_ai.core.types.model_registry import AbstractModelTier
from palatium_ai.domain.agents.evidence import CoverageWeights
from palatium_ai.domain.agents.execution import WORKER_STRATEGIES
from palatium_ai.domain.policies.critic_verdict import CriticThresholds
from palatium_ai.domain.policies.file_reference import ResolverConfig
from palatium_ai.domain.policies.turn_budget import EnforcementMode
from palatium_ai.domain.policies.types import (
    BudgetExhaustedWriter,
    CompletionProfile,
    ExecutionStrategy,
    GroundingMode,
    PresentationOwner,
    TaskKind,
)

DEFAULT_POLICY_PATH = Path(__file__).with_name("policy.yaml")

#: Strategies a Formatter may paint. ``reason_only`` is worker-less (no retrieval, no
#: tool evidence), so rendering it invents no document facts; the evidence-producing
#: strategies must be written by the worker that ran them (I11).
FORMATTER_SAFE_STRATEGIES: frozenset[ExecutionStrategy] = frozenset({"format_only", "reason_only", "ack_only"})

#: Strategies that produce the answer without a model writing it. A row with one of these
#: cannot have a writer: ``clarify``/``ack_only`` are templates, ``memory_lookup`` reads a
#: stored fact (I8). Keeping the set here means "deterministic" is one definition, not an
#: ``if strategy in …`` in the validator and another in the router.
DETERMINISTIC_STRATEGIES: frozenset[ExecutionStrategy] = frozenset({"clarify", "ack_only", "memory_lookup"})

#: The only rows whose exhausted turn still owes its whole answer without any work
#: (SPEC-007 §3): a stored identity fact, a capability card, a clarification question.
#: ``social_conversation`` is *not* here (ADR 0020 / alive 2026-12-01): social voice is
#: composed; an exhausted social turn exits honestly like every other composed row —
#: never with «Я на связи.» / a canned greeting. Everything else — including
#: ``response_formatting`` — must exit honestly: a user who asked «переформатируй в
#: таблицу» and got «Здравствуйте! Чем помочь?» was ignored (I7). The writer dispatches
#: on the same set, so the table and the renderer cannot disagree about who may be
#: deterministic.
DETERMINISTIC_EXHAUSTION_KINDS: frozenset[TaskKind] = frozenset(
    {"identity_question", "capability_discovery", "clarification_needed"}
)

#: Rows whose answer is a *read of stored state*, so an identical answer to an identical ask is
#: the truth, not a malfunction: «как меня зовут?» twice owes the same fact twice. The repeat
#: fuse still measures the pair (``same_ask_repeats``), but it must not report a fault here —
#: blaming the assistant for repeating a stored fact is a false admission. A composed answer
#: (including every social turn) is never exempt: a model rewording the same text twice is
#: exactly the defect X3 exists for.
IDEMPOTENT_ANSWER_KINDS: frozenset[TaskKind] = frozenset({"identity_question"})


class PolicyViolationError(ValueError):
    """The table contradicts an invariant, or misses a required row."""


class TurnPolicy(BaseModel):
    """One ``TaskKind`` row: what the turn is allowed to do."""

    model_config = ConfigDict(frozen=True)

    strategy: ExecutionStrategy
    grounding: GroundingMode
    #: ``None`` = deterministic template, no writer at all.
    writer: PresentationOwner | None
    tier: AbstractModelTier
    max_llm_calls: int = Field(ge=0)
    latency_budget_ms: int = Field(gt=0)
    #: What the turn owes when ``max_llm_calls`` runs out (SPEC-004 §10 п.4). Validated
    #: against the writer: an evidence-producing row must exit honestly, a template row
    #: must still answer — never "the budget ended" (see ``_exhaustion_problems``).
    budget_exhausted_writer: BudgetExhaustedWriter
    #: Researcher observation-loop ceiling (search→hydrate hops). Default 4 (P3); not
    #: an open ReAct loop — stop also when the open user_goal is reached.
    max_tool_hops: int = Field(default=4, ge=1, le=8)


class GroundingOverlay(BaseModel):
    """Document work raises grounding to ``required`` regardless of the intent row."""

    model_config = ConfigDict(frozen=True)

    intents: tuple[TaskKind, ...]
    when_resolved_attachment: bool


class TransformationBudgetOverlay(BaseModel):
    """Call/latency ceiling raised only for a Continuity ``transformation`` (expand)."""

    model_config = ConfigDict(frozen=True)

    max_llm_calls: int = Field(ge=0)
    latency_budget_ms: int = Field(gt=0)


class ToolSelectionBudget(BaseModel):
    """ADR 0033: what ONE intent's bounded tool-selection loop may spend.

    Every number here is a *ceiling on the loop*, not a target: the loop stops on the
    goal or on the first exhausted dial, and the stop reason is what the turn trace
    quotes. ``max_llm_calls`` is the selection steps only — the answer synthesis stays
    inside the intent row, so a loop turn costs at most ``row.max_llm_calls +
    loop.max_llm_calls`` and the guard sees that raise explicitly (``turn.budget.raised``).
    """

    model_config = ConfigDict(frozen=True)

    #: Tool calls the loop may make (the answer's own read is not counted twice: the
    #: pipeline path would have spent one of the row's hops either way).
    max_tool_hops: int = Field(ge=1, le=8)
    #: Selection steps. At least 2: one step to choose, one to confirm the goal is met.
    max_llm_calls: int = Field(ge=2, le=8)
    #: Total tokens the selection steps may consume before the loop stops.
    max_tokens: int = Field(ge=1_000, le=200_000)
    #: Chars of one tool observation the next step sees (prompt budget, not a truncation
    #: of the evidence: synthesis still reads the whole body).
    max_observation_chars: int = Field(ge=200, le=8_000)
    #: Completion ceiling for ONE selection step: the wire contract is one short JSON line,
    #: so a step that asks for thousands of tokens is a defect, not a budget.
    max_step_completion_tokens: int = Field(default=600, ge=128, le=4_096)
    #: Extra wall clock the loop may spend before the guard refuses the next call.
    max_extra_latency_ms: int = Field(ge=0, le=60_000)


class ToolSelectionPolicy(BaseModel):
    """The opt-in loop's per-intent budgets (absent key = the loop never runs)."""

    model_config = ConfigDict(frozen=True)

    version: int = Field(ge=1)
    intents: dict[TaskKind, ToolSelectionBudget] = Field(default_factory=dict)


class TurnBudgets(BaseModel):
    model_config = ConfigDict(frozen=True)

    max_revisions: int = Field(ge=0)
    max_cost_usd_per_turn: float = Field(gt=0.0)
    #: Process-wide concurrent LLM call ceiling (Harness semaphore). Same dial family as
    #: ``enforcement`` — product config in ``policy.yaml``, not a deploy secret / new env key.
    #: Subagent fan-out stays on ``ORCHESTRATION_MAX_PARALLEL_SUBAGENTS`` (ADR-0011).
    max_concurrent_llm_calls: int = Field(ge=1, le=128)
    #: How the pre-send guard may act on a verdict (SPEC-007 §6): ``off`` never binds a
    #: budget, ``shadow`` measures and logs, ``enforce`` refuses the request. No default on
    #: purpose — an absent dial is a config error, not a silent rollout decision.
    enforcement: EnforcementMode
    #: End of the shadow window (SPEC-007 §5). Required while ``enforcement == "shadow"``:
    #: a shadow mode without an end date is a stub, and "we will switch to enforce later"
    #: is the silent gate-weakening I12 forbids. The *expiry* is a governance test
    #: (``tests/contract/test_shadow_governance.py``), not a boot error: a docs deadline
    #: must not take production down, but it must turn the gate red until someone decides.
    shadow_deadline: date | None = None


class CompletionBudgetProfile(BaseModel):
    """One profile's completion ceiling — the number the Formatter requests."""

    model_config = ConfigDict(frozen=True)

    #: A ceiling below the formatter's own floor still wins (the floor is clamped down,
    #: not the cap up): a profile that says 768 must not silently request 1 024.
    max_completion_tokens: int = Field(ge=256, le=32_768)


class CompletionBudgetPolicy(BaseModel):
    """Per-profile completion ceilings (I9/I18) — measured, not hardcoded (ADR-0015)."""

    model_config = ConfigDict(frozen=True)

    measured_at: date
    #: ``p95 * multiplier`` is how a ceiling is derived from the measurement (owner rule).
    p95_multiplier: float = Field(ge=1.0, le=3.0)
    #: Tightest ``latency_budget_ms`` this axis serves; the calibration tool compares
    #: observed p95 latency against it and refuses ``--check`` above it.
    latency_reference_ms: int = Field(gt=0)
    #: Cap for the single repair after a length stop; validated to cover every profile.
    repair_ceiling_tokens: int = Field(ge=256, le=32_768)
    profiles: dict[CompletionProfile, CompletionBudgetProfile]


class IntentRetryConfig(BaseModel):
    """D9-2 calibration of the single Intent retry — provenance, not a code constant.

    Optional on purpose: until D10 measures the p95s the block is absent, the gate is
    closed and the tree stays green (MASTER_PLAN §3.2.7 п.2–3). An *absent* block is a
    documented state; a *malformed* one is a config error, hence the bounds below.
    """

    model_config = ConfigDict(frozen=True)

    measured_at: date
    #: ``measured_at + max_age_days < today`` closes the gate as ``expired``. Bounded so
    #: "10 years" cannot be written in as a way to never recalibrate.
    max_age_days: int = Field(ge=1, le=365)
    #: The model the numbers were measured on; compared with ``tier_small_model`` at boot.
    model: str = Field(min_length=1)
    #: p95 of one classifier call on this server (measured, ``docs/slo.md``).
    p95_classifier_ms: int = Field(gt=0)
    #: The writer's floor the retry must still leave room for — the retry may spend the
    #: classifier's second call, never the writer's only one.
    p95_writer_floor_ms: int = Field(ge=0)


class PolicyTable(BaseModel):
    """The shipped table (``policy.yaml``), schema-checked."""

    model_config = ConfigDict(frozen=True)

    version: int = Field(ge=1)
    #: ADR 0028 / B: when true, Formatter LLM uses ``intents.*.tier`` (abstract → runtime).
    #: Default false = kill-switch off. On the current gateway small≡mid upstream this
    #: knob is a **no-op** even when true (see ``writer_tier_guard.warn_if_writer_tier_noop``).
    writer_tier_from_policy: bool = False
    intents: dict[TaskKind, TurnPolicy]
    grounding_overlay: GroundingOverlay
    #: Optional per-transformation call/latency overlays (expand repair). Absent key =
    #: base intent row. Continuity rebinds after remap so non-expand KR stays tight.
    transformation_budgets: dict[str, TransformationBudgetOverlay] = Field(default_factory=dict)
    budgets: TurnBudgets
    #: Formatter completion ceilings by output profile (I9/I18). Required: a Formatter
    #: call without a ceiling would fall back to the provider default, which is exactly
    #: the unbounded request ADR-0015 measured as the incident's other half.
    completion_budget: CompletionBudgetPolicy
    critic: CriticThresholds
    #: Weights of ``Coverage.confidence`` (SPEC-001 §5/§7): a product threshold, so it lives
    #: in the table, not as ``0.5/0.3/0.2`` in ``evidence.py``. The model refuses weights
    #: that do not sum to 1.0.
    confidence: CoverageWeights
    #: Thread-file ranking (SPEC-002 §12 п.3). Its own validator refuses a table that
    #: would let a default pick outrank a named file, so a bad edit is a boot error.
    resolver: ResolverConfig
    #: D9-2: the retry's calibration. ``None`` closes the gate as ``missing`` — the
    #: documented state until D10 measures the p95s, not a silently working feature.
    intent_retry: IntentRetryConfig | None = None
    #: ADR 0033: bounded model-driven tool selection budgets. Absent key = the loop has
    #: no allowance at all, so the feature flag alone cannot start an unbounded loop.
    tool_selection: ToolSelectionPolicy | None = None
    invariants: tuple[str, ...]


def load_policy(path: Path = DEFAULT_POLICY_PATH) -> PolicyTable:
    """Parse ``policy.yaml`` into the typed table.

    Raises:
    ------
    PolicyViolationError
        The file is unreadable, not a mapping, or does not match the schema.

    """
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:  # config lives next to the code; missing file is a packaging bug
        msg = f"policy table {path} is unreadable: {exc}"
        raise PolicyViolationError(msg) from exc
    if not isinstance(raw, dict):
        msg = f"policy table {path} must be a mapping, got {type(raw).__name__}"
        raise PolicyViolationError(msg)
    try:
        return PolicyTable.model_validate(raw)
    except ValidationError as exc:
        msg = f"policy table {path} does not match the schema: {exc}"
        raise PolicyViolationError(msg) from exc


def validate_policy(table: PolicyTable) -> None:
    """Fail-fast rules that encode I2 and I11 into the table itself.

    Every message names the intent and the invariant, because the operator's next action
    is to edit one row — "policy is invalid" alone would send them hunting.
    """
    problems: list[str] = []

    missing = sorted(set(get_args(TaskKind)) - set(table.intents))
    if missing:
        problems.append(f"missing rows for task kinds {missing} (every closed-list kind needs a policy)")

    for kind, row in table.intents.items():
        problems.extend(_grounding_problems(kind, row))
        problems.extend(_writer_problems(kind, row))
        problems.extend(_exhaustion_problems(kind, row))

    problems.extend(_completion_budget_problems(table.completion_budget))
    problems.extend(_idempotent_answer_problems(table))
    problems.extend(_tool_selection_problems(table))

    if table.budgets.enforcement == "shadow" and table.budgets.shadow_deadline is None:
        problems.append(
            "budgets: enforcement=shadow needs shadow_deadline (SPEC-007 §5) — "
            "a shadow mode without an end date is a stub, not a rollout"
        )

    if problems:
        raise PolicyViolationError("policy table violates the constitution: " + "; ".join(problems))


def _idempotent_answer_problems(table: PolicyTable) -> list[str]:
    """X3: only a stored-state row may be exempt from the repeat fuse.

    An exemption says "repeating this is true, not a fault". A model-composed answer has no
    such property: the same text twice to the same ask is the defect the fuse reports. So the
    set must name rows that exist and that have no writer at all — checked at startup, where
    the operator's next action is still one YAML line.
    """
    unknown = sorted(IDEMPOTENT_ANSWER_KINDS - set(table.intents))
    if unknown:
        return [f"idempotent answers: {unknown} have no policy row (every exempt kind needs a row)"]
    writable = sorted(kind for kind in IDEMPOTENT_ANSWER_KINDS if table.intents[kind].writer is not None)
    if writable:
        return [
            f"idempotent answers: {writable} have a writer — a composed answer can never be "
            "exempt from the repeat fuse (the fuse would stop reporting a real repeat, X3)"
        ]
    return []


def _tool_selection_problems(table: PolicyTable) -> list[str]:
    """ADR 0033: the loop's ceiling may never exceed the row it runs inside.

    The bounded loop is an *alternative planner*, not a second graph: a budget that
    outran the intent row's own hop ceiling (``max_tool_hops``) would let the loop do
    more tool work than the table ever admits for that intent. Only a row that plans
    retrieval can host the loop — anything else (deterministic, tool-execution) has no
    candidate-selection step to hand to a model.
    """
    policy = table.tool_selection
    if policy is None:
        return []
    problems: list[str] = []
    for kind, budget in policy.intents.items():
        row = table.intents.get(kind)
        if row is None:
            problems.append(f"tool_selection: {kind} has no policy row (every loop intent needs one)")
            continue
        if row.strategy != "retrieve_then_reason":
            problems.append(
                f"tool_selection: {kind} — the bounded loop replaces retrieval planning, "
                f"strategy must be retrieve_then_reason, got {row.strategy}"
            )
        if budget.max_tool_hops > row.max_tool_hops:
            problems.append(
                f"tool_selection: {kind} — max_tool_hops={budget.max_tool_hops} exceeds the row's "
                f"{row.max_tool_hops} (the loop may not outplan the table)"
            )
    return problems


def _completion_budget_problems(budget: CompletionBudgetPolicy) -> list[str]:
    """I9/I18 + ADR-0015: every output profile has a ceiling, and the table is ordered.

    The order is the measurement's shape, not taste: a one-line utterance cannot be
    allowed more tokens than an extraction, and no profile may outgrow the repair cap
    (otherwise a "single repair" could request more than the table ever describes).
    """
    problems: list[str] = []
    expected = set(get_args(CompletionProfile))
    missing = sorted(expected - set(budget.profiles))
    unknown = sorted(set(budget.profiles) - expected)
    if missing:
        problems.append(f"completion_budget: missing profiles {missing} (every profile needs a ceiling)")
    if unknown:
        problems.append(f"completion_budget: unknown profiles {unknown} (closed list)")

    ceilings = {name: row.max_completion_tokens for name, row in budget.profiles.items()}
    order: tuple[CompletionProfile, ...] = ("prose", "extraction", "analysis", "comparison", "procedural_drafting")
    for narrow, wide in pairwise(order):
        if narrow in ceilings and wide in ceilings and ceilings[narrow] > ceilings[wide]:
            problems.append(
                f"completion_budget: {narrow} ({ceilings[narrow]}) must not exceed {wide} ({ceilings[wide]}) "
                "(a shorter output cannot be allowed more tokens than a longer one, ADR-0015)"
            )
    over_repair = sorted(name for name, tokens in ceilings.items() if tokens > budget.repair_ceiling_tokens)
    if over_repair:
        problems.append(
            f"completion_budget: profiles {over_repair} exceed repair_ceiling_tokens="
            f"{budget.repair_ceiling_tokens} (the repair cap must cover every profile)"
        )
    if ceilings.get("default", 0) < max(ceilings.values(), default=0):
        problems.append("completion_budget: default must be the widest ceiling (it is the no-signal bound)")
    return problems


def _grounding_problems(kind: TaskKind, row: TurnPolicy) -> list[str]:
    """I2: required grounding without retrieval (or without a call to do it) is unattainable."""
    if row.grounding != "required":
        return []
    problems: list[str] = []
    if row.strategy != "retrieve_then_reason":
        problems.append(f"{kind}: I2 — grounding=required needs strategy=retrieve_then_reason, got {row.strategy}")
    if row.max_llm_calls < 1:
        problems.append(f"{kind}: I2 — grounding=required needs at least one LLM call")
    return problems


def _writer_problems(kind: TaskKind, row: TurnPolicy) -> list[str]:
    """I11: whoever holds the evidence writes the answer; a template needs no writer."""
    problems: list[str] = []
    if row.grounding == "required" and row.writer != "worker":
        problems.append(f"{kind}: I11 — grounding=required needs writer=worker, got {row.writer}")
    if row.writer == "worker" and row.strategy not in WORKER_STRATEGIES:
        problems.append(f"{kind}: I11 — writer=worker cannot paint strategy {row.strategy}")
    if row.strategy in DETERMINISTIC_STRATEGIES and row.writer is not None:
        problems.append(f"{kind}: strategy={row.strategy} is deterministic, writer must be null")
    if (
        row.writer == "formatter"
        and row.strategy not in FORMATTER_SAFE_STRATEGIES
        and row.strategy not in DETERMINISTIC_STRATEGIES
    ):
        problems.append(
            f"{kind}: I11 — writer=formatter cannot paint evidence strategy {row.strategy}; "
            "the worker that ran retrieval must write it"
        )
    if row.max_llm_calls == 0 and row.writer is not None:
        problems.append(f"{kind}: I11 — writer={row.writer} needs a call, but max_llm_calls=0")
    if row.strategy == "memory_lookup" and row.max_llm_calls > 1:
        # I8: the answer is read from the fact store, so the row owes no call beyond the
        # classifier that labelled the turn (SPEC-004 §10 п.4, вариант (b)). A zero ceiling
        # was unreachable — the classifier had already run — and reported `would_exhaust`
        # on every profile turn (S3).
        problems.append(
            f"{kind}: I8 — memory_lookup answers from stored facts; "
            "the only call it may allow is the classifier (max_llm_calls must be <= 1)"
        )
    return problems


def _exhaustion_problems(kind: TaskKind, row: TurnPolicy) -> list[str]:
    """What the turn owes when the call budget runs out, tied to *who writes the answer*.

    Two rules, one source (``policy.yaml``), because the alternative is per-row taste:

    * an evidence-producing row (``writer=worker``) may only exit honestly with what it
      proved (I1/I2);
    * ``deterministic`` is allowed **only** for the three rows whose whole answer exists
      without any work (``DETERMINISTIC_EXHAUSTION_KINDS``: identity fact, capability card,
      clarification). Social is composed and exits honestly. Every other row —
      ``response_formatting`` included — exits honestly. A greeting in place of a requested
      table is not a degradation, it is ignoring the request (I7).

    This function **only checks** consistency: ``budget_exhausted_writer`` is a required
    field of the row, so ``policy.yaml`` remains the single source of the outcome. A
    default here would be a second source that silently disagrees with the file.
    """
    allowed = sorted(DETERMINISTIC_EXHAUSTION_KINDS)
    expected: BudgetExhaustedWriter = "deterministic" if kind in DETERMINISTIC_EXHAUSTION_KINDS else "honest_exit"
    if row.writer == "worker":
        expected = "honest_exit"
    if row.budget_exhausted_writer == expected:
        return []
    return [
        f"{kind}: budget_exhausted_writer must be {expected}: deterministic is only allowed for {allowed}, "
        f"and a worker row always exits honestly, got {row.budget_exhausted_writer} "
        "(I1/I2: prose over unproven evidence is forbidden)"
    ]


@lru_cache(maxsize=1)
def shipped_policy() -> PolicyTable:
    """Load and validate the packaged table once per process (startup fail-fast)."""
    table = load_policy()
    validate_policy(table)
    return table


def critic_thresholds() -> CriticThresholds:
    """I10 severity floors from the table — never constants at the call site."""
    return shipped_policy().critic


def coverage_weights() -> CoverageWeights:
    """Weights of ``Coverage.confidence`` (SPEC-001 §5) — read from the table, never in code.

    One accessor for every producer of a measured confidence: the deterministic writer and the
    ``agent.worker.execution`` line must agree on the number, or the log and the answer graded
    by the same turn would disagree about the same measurement (050).
    """
    return shipped_policy().confidence


def completion_budget(profile: CompletionProfile) -> int:
    """Completion ceiling for one output profile (I9/I18) — the table, not a constant."""
    return shipped_policy().completion_budget.profiles[profile].max_completion_tokens


def repair_completion_ceiling() -> int:
    """Cap for the single repair attempt after a length stop (ADR-0015)."""
    return shipped_policy().completion_budget.repair_ceiling_tokens


def turn_policy(task_kind: TaskKind) -> TurnPolicy:
    """The row that governs this task kind (the table is the answer, not a second map).

    Callers that used to branch on ``if intent == "…"`` read the row instead, so a routing
    change is a YAML edit reviewed in one place (SPEC-004 §4).
    """
    return shipped_policy().intents[task_kind]


def turn_policy_for_transformation(
    task_kind: TaskKind,
    transformation: str | None,
) -> TurnPolicy:
    """Intent row with an optional Continuity ``transformation`` budget overlay.

    Expand repair needs ``max_llm_calls=6`` / 25s; ordinary ``knowledge_request`` must not
    inherit that ceiling. Overlay keys are closed by the YAML table (``expand`` today).
    """
    row = turn_policy(task_kind)
    key = (transformation or "").strip()
    if not key:
        return row
    overlay = shipped_policy().transformation_budgets.get(key)
    if overlay is None:
        return row
    return row.model_copy(
        update={
            "max_llm_calls": overlay.max_llm_calls,
            "latency_budget_ms": overlay.latency_budget_ms,
        }
    )


def writer_tier_from_policy_enabled() -> bool:
    """Kill-switch for Formatter reading ``intents.*.tier`` (ADR 0028 stage 4 / B)."""
    return shipped_policy().writer_tier_from_policy


def tool_selection_budget(task_kind: TaskKind) -> ToolSelectionBudget | None:
    """ADR 0033 loop allowance for one intent, or ``None`` when the table grants none."""
    policy = shipped_policy().tool_selection
    if policy is None:
        return None
    return policy.intents.get(task_kind)


def turn_policy_with_tool_loop(task_kind: TaskKind) -> TurnPolicy | None:
    """The row plus the loop's own allowance — what ``raise_current_turn_budget`` binds.

    ``None`` when the table grants no loop budget. The raised numbers are the row's plus
    the loop's, so an operator reading ``turn.budget.raised`` sees the whole allowance of
    a loop turn in one place instead of two tables that must be added by hand.
    """
    budget = tool_selection_budget(task_kind)
    if budget is None:
        return None
    row = turn_policy(task_kind)
    return row.model_copy(
        update={
            "max_llm_calls": row.max_llm_calls + budget.max_llm_calls,
            "latency_budget_ms": row.latency_budget_ms + budget.max_extra_latency_ms,
        }
    )


def grounding_floor(task_kind: TaskKind, *, resolved_attachment: bool) -> GroundingMode:
    """Lowest grounding the table allows for this turn (I2 overlay applied).

    The table is a *floor*, not a ceiling: a turn the classifier marked ``required`` keeps
    it even when the row says ``optional``, because lowering it is exactly how the logged
    ``reason_only`` turn answered over nothing (SPEC-004 §1). The overlay raises document
    work to ``required`` when the dialog holds the file the ask targets.
    """
    table = shipped_policy()
    mode: GroundingMode = table.intents[task_kind].grounding
    overlay = table.grounding_overlay
    if overlay.when_resolved_attachment and resolved_attachment and task_kind in overlay.intents:
        return "required"
    return mode


def resolver_config() -> ResolverConfig:
    """Thread-file ranking policy from the table (SPEC-002 §12 п.3).

    Ranking orders a card and feeds ``score_top``/``score_margin``; identity stays with
    ``FileReferencePolicy``'s structural rules. Reading it here (not in ``domain``)
    keeps the domain layer free of config I/O (SPEC-002 §2).
    """
    return shipped_policy().resolver


def shipped_policy_version() -> str:
    """Version of the loaded table as the string ``TurnState.policy_version`` stores.

    One spelling for a value compared across turns: a turn started under a different table is
    a different turn (SPEC-002 §4), so the identifier comes from the table itself.
    """
    return f"v{shipped_policy().version}"


__all__ = [
    "DEFAULT_POLICY_PATH",
    "DETERMINISTIC_STRATEGIES",
    "FORMATTER_SAFE_STRATEGIES",
    "IDEMPOTENT_ANSWER_KINDS",
    "CompletionBudgetPolicy",
    "CompletionBudgetProfile",
    "GroundingOverlay",
    "IntentRetryConfig",
    "PolicyTable",
    "PolicyViolationError",
    "ToolSelectionBudget",
    "ToolSelectionPolicy",
    "TransformationBudgetOverlay",
    "TurnBudgets",
    "TurnPolicy",
    "completion_budget",
    "coverage_weights",
    "critic_thresholds",
    "grounding_floor",
    "load_policy",
    "repair_completion_ceiling",
    "resolver_config",
    "shipped_policy",
    "shipped_policy_version",
    "tool_selection_budget",
    "turn_policy",
    "turn_policy_for_transformation",
    "turn_policy_with_tool_loop",
    "validate_policy",
    "writer_tier_from_policy_enabled",
]
