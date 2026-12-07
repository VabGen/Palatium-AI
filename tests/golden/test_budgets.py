# tests/golden/test_budgets.py

"""SPEC-004 §8: the routing/budget matrix the table promises, kind by kind.

What this gate is: for every kind in the closed list, the turn's *decision* is pinned —
which node ``route_after_intent`` hands the turn to, which route the Supervisor picks,
which strategy the planner produces, and the row's writer and call/latency ceilings. A
table edit that changes a route cannot land without editing this matrix in the same PR,
which is the review point the DoD asks for.

What this gate is **not**: the «18 реальных ходов «было → стало»» table of SPEC-004 §8.
Those numbers come from live ``agent.turn.hops`` logs, and the repository has no log
snapshot to replay — reconstructing them here would mean inventing measurements. The
measured columns this wave *does* have (identity turn: 0 answer-path calls; formatter is
the sole writer on a social row) live in ``tests/golden/test_identity_fast_path.py`` and
``tests/contract/test_writer_ceiling.py``. The live table stays open in §8.

Rows are keyed by the **effective** kind the graph routes on (ContinuityPolicy may remap
``clarification_needed``), so the matrix asserts what a turn actually does, not what the
raw label says.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from palatium_ai.application.orchestration import policy, selectors
from palatium_ai.application.orchestration.nodes import route_after_intent
from palatium_ai.application.services.execution_planner import ExecutionPlanner
from palatium_ai.core.types.graph_nodes import NODE_CONTEXT_ENRICHER_CONTINUATION, NODE_IDENTITY_REPLY
from palatium_ai.domain.agents.context_weaver import ContextWeaverInput
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.agents.supervisor import SupervisorInput
from palatium_ai.domain.policies.types import ExecutionStrategy, TaskKind
from tests.conftest import run_supervisor

_TABLE = policy.shipped_policy()


@dataclass(frozen=True)
class _Row:
    """One decision row: what the turn does and what the table allows it."""

    node: str
    route: str
    #: Planner output, or ``None`` when the turn never reaches the planner (fast path).
    planner_strategy: ExecutionStrategy | None
    writer: str | None
    max_llm_calls: int
    latency_budget_ms: int
    #: What the turn owes if the call budget runs out (SPEC-004 §10 п.4).
    budget_exhausted_writer: str


#: The matrix. Values are asserted, not derived from the table — deriving them would make
#: the test agree with any edit. ``strategy``/``writer``/budgets come from the policy rows
#: by design (the table is the SoT); ``node``/``route``/``planner`` are the code's answer.
_MATRIX: dict[TaskKind, _Row] = {
    "identity_question": _Row(
        node=NODE_IDENTITY_REPLY,
        route="researcher",
        # The planner never runs on this row: the turn ends at ``identity_reply``. Its
        # strategy is read from the table by ``selectors.selected_strategy`` instead.
        planner_strategy=None,
        writer=None,
        # S3: the classifier that selected this row already spent one request — the unit is
        # the whole turn (SPEC-004 §10 п.4, вариант (b)), so the ceiling is exactly that one.
        max_llm_calls=1,
        latency_budget_ms=800,
        budget_exhausted_writer="deterministic",
    ),
    "social_conversation": _Row(
        node=NODE_CONTEXT_ENRICHER_CONTINUATION,
        route="formatter",
        planner_strategy="format_only",
        writer="formatter",
        # ADR 0020 / 0028: the classifier labels the turn, the writer composes it. When
        # the writer call is gone, the turn exits honestly — a canned greeting would
        # pretend the model answered (I13 / I20 retirement of the social template).
        # R1 reserve (D9-2): 3 = label + writer + one Intent retry, and the retry is gated
        # closed until D10 measures it — the ceiling reserves room, it does not spend it.
        max_llm_calls=3,
        latency_budget_ms=3000,
        budget_exhausted_writer="honest_exit",
    ),
    "response_formatting": _Row(
        node=NODE_CONTEXT_ENRICHER_CONTINUATION,
        route="formatter",
        planner_strategy="format_only",
        writer="formatter",
        # SPEC-004 §10 п.4: route + writer is the minimum pipeline for a format turn.
        # R1 reserve (D9-2): third call is the gated Intent retry (see social row).
        max_llm_calls=3,
        latency_budget_ms=3000,
        # Not a template: «переформатируй в таблицу» answered with a greeting ignores the
        # request (writer defect ①, SPEC-007 §3). ``validate_policy`` rejects the opposite
        # value because the kind is outside ``DETERMINISTIC_EXHAUSTION_KINDS``.
        budget_exhausted_writer="honest_exit",
    ),
    "capability_discovery": _Row(
        node=NODE_CONTEXT_ENRICHER_CONTINUATION,
        route="researcher",
        planner_strategy="reason_only",
        writer="formatter",
        # D11: the Formatter is the writer, so the ceiling must afford the judged route —
        # label + researcher + Critic + writer = 4 (T-R1a measures the graph, not the row).
        # The pass path spends 2 because the draft renders deterministically; 4 is sized by
        # the expensive healthy turn, never by the cheap one.
        max_llm_calls=4,
        # D10 (2026-11-26, cache-free): classifier p95 1228 + researcher p95 2162 + render 5
        # = 3395 ms. The old 2000 was unreachable by the healthy path itself; T-R1a's latency
        # axis reads the same fixture (tests/golden/fixtures/turn_latency_p95_2026-11-26.json).
        latency_budget_ms=3500,
        budget_exhausted_writer="deterministic",
    ),
    "knowledge_request": _Row(
        node=NODE_CONTEXT_ENRICHER_CONTINUATION,
        route="researcher",
        planner_strategy="retrieve_then_reason",
        writer="worker",
        # Base KR row; expand overlay (6 / 25000) binds only after Continuity remap.
        max_llm_calls=4,
        latency_budget_ms=15000,
        budget_exhausted_writer="honest_exit",
    ),
    "general_request": _Row(
        node=NODE_CONTEXT_ENRICHER_CONTINUATION,
        route="researcher",
        # P7 step 3: an ask that carries its own payload and names no source. There is
        # nothing to retrieve, so the planner answers `reason_only` — the same strategy the
        # capability row uses for a turn that reasons over its own text.
        planner_strategy="reason_only",
        writer="worker",
        # I11: code, a calculation or an explanation is authored work, so the worker writes
        # it; the Formatter only paints it. Ceilings are the base KR shape (label + worker,
        # with room for one judge and one writer) — no retrieval hop exists to spend.
        max_llm_calls=4,
        latency_budget_ms=15000,
        budget_exhausted_writer="honest_exit",
    ),
    "multi_step_workflow": _Row(
        node=NODE_CONTEXT_ENRICHER_CONTINUATION,
        route="researcher",
        planner_strategy="retrieve_then_reason",
        writer="worker",
        max_llm_calls=8,
        latency_budget_ms=30000,
        budget_exhausted_writer="honest_exit",
    ),
    "tool_execution": _Row(
        node=NODE_CONTEXT_ENRICHER_CONTINUATION,
        route="researcher",
        # The planner ran with no capability index (this harness), so it fails closed to
        # ``retrieve_then_reason`` instead of the row's ``direct_tool_call``. The row is
        # the contract for a turn that *has* a resolved tool; the matrix records both
        # facts instead of hiding one of them.
        planner_strategy="retrieve_then_reason",
        writer="worker",
        # 2026-11-26 (§3.2.7 п.9): healthy 4 + one revision 2. `budgets.max_revisions` became
        # a live bound, so a revision really happens and the old 4 ran out mid-loop
        # (T-R1a's revision axis: tests/contract/test_turn_budget_covers_healthy_path.py).
        max_llm_calls=6,
        latency_budget_ms=20000,
        budget_exhausted_writer="honest_exit",
    ),
    "clarification_needed": _Row(
        node=NODE_CONTEXT_ENRICHER_CONTINUATION,
        route="researcher",
        planner_strategy="retrieve_then_reason",
        writer="worker",
        # Remapped onto knowledge_request — same base ceilings (expand overlay is separate).
        max_llm_calls=4,
        latency_budget_ms=15000,
        budget_exhausted_writer="honest_exit",
    ),
}


def _state(kind: TaskKind) -> dict[str, Any]:
    output = IntentClassifierOutput(
        task_kind=kind,
        requires_mcp=False,
        confidence=0.9,
        reasoning="matrix",
        # Narrow memory_lookup needs an explicit ProfileSlot + high confidence.
        identity_ask_axis="user.preferred_name" if kind == "identity_question" else "none",
    )
    classification = IntentTaskResult(
        task_id="task-matrix",
        agent_role="intent_classifier",
        status="success",
        confidence=0.9,
        output=output,
    )
    return {
        "task_id": "task-matrix",
        "thread_id": "thread-matrix",
        "user_text": "текст хода",
        "classification": classification,
    }


def _effective_kind(kind: TaskKind) -> TaskKind:
    return selectors.resolved_task_kind(_state(kind))  # type: ignore[arg-type]


_EFFECTIVE: dict[TaskKind, TaskKind] = {kind: _effective_kind(kind) for kind in _MATRIX}


def test_the_matrix_covers_every_closed_list_kind() -> None:
    """A new kind without a row is a route nobody decided — the matrix must notice."""
    assert set(_MATRIX) == set(_TABLE.intents), "matrix rows and closed-list kinds disagree"
    # A remap lands the turn on a *different* kind; that row is what the assertions above
    # read, so a remap onto a kind without a matrix row would be a route nobody decided.
    assert set(_EFFECTIVE.values()) <= set(_MATRIX), (
        f"remapped turns land on a kind without a matrix row: {sorted(set(_EFFECTIVE.values()) - set(_MATRIX))}"
    )


@pytest.mark.parametrize("kind", sorted(_MATRIX))
def test_route_after_intent_matches_the_matrix(kind: TaskKind) -> None:
    """Deterministic rows leave the pipeline; every other row keeps it."""
    assert route_after_intent(_state(kind)) == _MATRIX[kind].node  # type: ignore[arg-type]


def test_only_memory_lookup_rows_skip_the_pipeline() -> None:
    """The fast path is the strategy, not the label: one entry point for the shortcut."""
    for kind in _MATRIX:
        row = _TABLE.intents[_EFFECTIVE[kind]]
        node = route_after_intent(_state(kind))  # type: ignore[arg-type]
        assert (node == NODE_IDENTITY_REPLY) is (row.strategy == "memory_lookup"), kind


@pytest.mark.asyncio()
@pytest.mark.parametrize("kind", sorted(_MATRIX))
async def test_supervisor_and_planner_agree_with_the_matrix(kind: TaskKind) -> None:
    """The route and the strategy are decided by code, not by the model's wording."""
    effective = _EFFECTIVE[kind]
    supervisor = await run_supervisor(
        SupervisorInput(
            task_id="task-matrix",
            user_text="текст хода",
            task_kind=effective,
            requires_mcp=False,
            candidate_capabilities=(),
            classification_confidence=0.9,
        ),
    )
    assert supervisor.output is not None
    # The matrix is keyed by the declared kind, but route and strategy answer for the
    # *effective* one: Continuity remaps (`clarification_needed` → `knowledge_request`,
    # and P7 step 3 demotes a source-less `knowledge_request` → `general_request`), so
    # asserting the declared row's strategy would demand retrieval from a turn that has
    # nothing to retrieve. ``_MATRIX`` therefore carries a row for every reachable
    # effective kind, and a missing one fails here instead of being waived.
    assert supervisor.output.route == _MATRIX[effective].route

    if _MATRIX[effective].planner_strategy is None:
        # The fast path ends before weaving, so the strategy is not the planner's output:
        # the selector reads it from the table row (a "reason_only" label here would tell
        # HITL and metrics the worker reasoned over evidence it never had).
        assert selectors.selected_strategy(_state(kind)) == _TABLE.intents[effective].strategy  # type: ignore[arg-type]
        return

    bundle = await ExecutionPlanner(capability_index=None).build(
        ContextWeaverInput(
            task_id="task-matrix",
            user_text="текст хода",
            task_kind=effective,
            route=supervisor.output.route,
            route_plan=supervisor.output.plan,
            requires_mcp=False,
            candidate_capabilities=(),
        )
    )
    assert bundle.selected_strategy == _MATRIX[effective].planner_strategy


@pytest.mark.parametrize("kind", sorted(_MATRIX))
def test_the_table_row_matches_the_matrix(kind: TaskKind) -> None:
    """Writer and ceilings come from the table — the edit point this test protects.

    Compared on the effective kind, exactly like the routing axis above: a remapped turn
    is governed by the row it lands on, so pairing ``_TABLE[effective]`` with
    ``_MATRIX[declared]`` would pin one row's numbers to another row's name. The
    ``clarification_needed`` case is what keeps the raw ``knowledge_request`` row honest
    now that a source-less knowledge ask is demoted to ``general_request``.
    """
    effective = _EFFECTIVE[kind]
    row = _TABLE.intents[effective]
    expected = _MATRIX[effective]

    assert row.writer == expected.writer
    assert row.max_llm_calls == expected.max_llm_calls
    assert row.latency_budget_ms == expected.latency_budget_ms
    assert row.budget_exhausted_writer == expected.budget_exhausted_writer


def test_a_deterministic_row_has_no_writer_and_a_deterministic_exit() -> None:
    """A template answer, and a template *even when the budget runs out* (SPEC-004 §10 п.4).

    Rows are read raw (not through the Continuity remap) so every deterministic row is
    covered, including ``clarification_needed``: its one allowed call is the classifier
    that produced the label, never a writer. ``identity_question`` is the same one call
    (S3): the profile read is a store lookup, not a model request.
    """
    for kind in _MATRIX:
        row = _TABLE.intents[kind]
        if row.strategy not in policy.DETERMINISTIC_STRATEGIES:
            continue
        assert row.writer is None, kind
        assert row.budget_exhausted_writer == "deterministic", kind
        assert row.max_llm_calls <= 1, kind


def test_every_worker_row_exits_honestly_not_with_a_template() -> None:
    """I1/I2: an unproven worker answer names what is missing instead of pretending."""
    for kind, row in _TABLE.intents.items():
        if row.writer != "worker":
            continue
        assert row.budget_exhausted_writer == "honest_exit", kind


def test_a_deterministic_row_has_no_prose_author_and_no_second_call() -> None:
    """I8 + S3: no generation on the answer path; one call is the classifier's label."""
    for kind in _MATRIX:
        row = _TABLE.intents[_EFFECTIVE[kind]]
        if row.strategy not in policy.DETERMINISTIC_STRATEGIES:
            continue
        assert row.writer is None, kind
        assert row.max_llm_calls <= 1, kind
    # The profile row specifically: its single allowed call is the classifier, and a zero
    # ceiling would have been unattainable (S3).
    assert _TABLE.intents["identity_question"].max_llm_calls == 1


def test_the_clarification_row_allows_the_call_that_produced_its_label() -> None:
    """SPEC-004 §10 п.4: unit (b) makes ``0`` unattainable — the classifier already ran.

    Read raw, not through the Continuity remap: the remapped turn is a knowledge request,
    while this row governs the choice card that the label ``clarification_needed`` opens.
    """
    row = _TABLE.intents["clarification_needed"]

    assert row.max_llm_calls == 1
    assert row.budget_exhausted_writer == "deterministic"
