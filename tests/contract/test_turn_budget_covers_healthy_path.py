# tests/contract/test_turn_budget_covers_healthy_path.py

"""T-R1a (calls axis): the routing table must be able to afford its own healthy path.

D11: ``capability_discovery`` shipped ``max_llm_calls: 1`` while the row's writer is the
Formatter. The classifier spends that single call, so every healthy turn of this kind was
already over budget — invisible under ``enforcement="shadow"`` (the guard only reports), and
a deterministic answer under ``enforce``: the D7 defect in a different row.

The gate is a measurement, not an inference from the strategy name. The turn runs through the
real graph with ``FakeLLMPort``, and each call is read from ``harness.llm_call`` — the
pre-send line that ``TurnTokenCollector.attempts`` also counts (I16). Every scenario is a
healthy turn: nothing fails, nothing is retried.

| Scenario | Worker confidence | Critic | Writer | Calls |
|---|---|---|---|---|
| A ``draft_is_the_answer`` | 1.0 | passthrough (no call) | deterministic render, no call | 2 |
| B ``judge_turn`` | 0.6 | ``default_quality_gate`` (1 call) | Formatter LLM (1 call) | 4 |

**Why A spends two and not three.** The plan (§3.2.7 п.1) assumed a writer call on the
pass path. Measured on this tree: at ``worker_confidence=1.0`` the Critic passes through and
``try_formatter_fast_path`` builds the document from the draft itself
(``formatter.fast_path``, ``formatter_mode="deterministic"``), so the Formatter never sends a
request — ``intent + researcher`` only. B is the expensive healthy turn, and it is the one
the ceiling must afford: 1 label + 1 researcher + 1 judge + 1 writer = 4.
Pinning A at its measured 2 keeps the claim honest; inventing a third call to match the plan
would have made the test agree with an assumption instead of the graph.

Why ``shadow`` is asserted, not assumed: under ``enforce`` the guard would cut the turn at
the ceiling, so the measurement would report the ceiling back instead of the healthy path.

The latency axis of T-R1a (``latency_budget_ms >= Σ p95``) was deliberately absent while
there was no cache-free measurement: a green number invented here would be the "unmeasured"
defect the plan forbids. It now lands in the second half of this file, reading
``tests/golden/fixtures/turn_latency_p95_2026-11-26.json``: cache-free p95 per node, per
row path. A row passes only when its own ``latency_budget_ms`` covers the sum of the p95
of the nodes that row really spends. ``capability_discovery`` was 2000 against a measured
3395 (classifier 1228 + researcher 2162 + render 5) and was raised to 3500 in the same
change — the same class of defect as D11, one axis over.

That sum is the *pass* path. The judged turn swaps the deterministic render for a writer
request and adds a Critic call, and no capture in this repository contains that Critic
call — so the fixture states the judged lower bound from the nodes that are measured
(3740 ms) and keeps the gap in writing until the row covers it. Coverage is closed on both
sides as well: every row that owns a writer is either measured or declared ``unmeasured``
with a reason, so a new row cannot slip past the axis by simply not being parametrized.
"""

from __future__ import annotations

import json

from collections.abc import Iterable
from typing import Any, Final, cast

import pytest

from structlog.testing import capture_logs

from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.agents.intent_classifier import INTENT_CLASSIFIER_CONFIG, IntentClassifierAgent
from palatium_ai.application.orchestration import policy
from palatium_ai.application.orchestration.agent_registry import GraphAgents
from palatium_ai.application.orchestration.graph import build_agent_graph
from palatium_ai.application.services.intent_hitl_flow import max_quality_revisions
from palatium_ai.application.services.intent_service import IntentService
from palatium_ai.domain.agents.execution import WORKER_STRATEGIES
from tests.conftest import (
    FakeDialogTurnStore,
    FakeLLMPort,
    make_analyst_agent,
    make_coder_agent,
    make_continuation_agent,
    make_critic_agent,
    make_formatter_agent,
    make_graph_checkpointer,
    make_memory_hitl_stack,
    make_researcher_agent,
    make_supervisor_agent,
    make_weaving_agent,
)
from tests.support.invariants import REPO_ROOT

_USER = "user-budget"
_ORG = "org-budget"
_ROW = "capability_discovery"

_CLASSIFICATION = json.dumps(
    {
        "task_kind": _ROW,
        "requires_mcp": False,
        "candidate_capabilities": [],
        "grounding": "none",
        "confidence": 0.9,
        "reasoning": "asks what the assistant can do",
    }
)
_SUMMARY = "Я умею читать документы, готовить сводки и проводить встречи."
_CRITIC = '{"accuracy_score": 9, "safety_score": 9, "requires_review": false, "summary": "ok"}'


def _formatter_json(text: str) -> str:
    return json.dumps(
        {
            "schema_version": 1,
            "locale": "ru-RU",
            "title": None,
            "blocks": [{"type": "paragraph", "text": text}],
            "actions": [],
            "meta": {"confidence": 0.9, "requires_review": False, "source_refs": []},
        }
    )


class _FakeSessionService:
    async def touch_session(self, **_kwargs: object) -> None:
        return None

    async def assert_thread_access(self, **_kwargs: object) -> None:
        return None

    async def get_session(self, **_kwargs: object) -> object:
        return None


def _build_service(*, worker_confidence: float) -> IntentService:
    """Real graph; each agent owns the harness that carries its own fake."""
    intent_harness = Harness(llm=FakeLLMPort(_CLASSIFICATION))
    intent_agent = IntentClassifierAgent(intent_harness, INTENT_CLASSIFIER_CONFIG)  # type: ignore[arg-type]
    researcher_llm = FakeLLMPort(json.dumps({"summary": _SUMMARY, "confidence": worker_confidence, "sources_used": []}))
    graph_harness = Harness(llm=FakeLLMPort("{}"))
    graph = build_agent_graph(
        GraphAgents(
            continuation_agent=make_continuation_agent(harness=graph_harness),
            intent_agent=intent_agent,
            supervisor_agent=make_supervisor_agent(graph_harness),
            weaving_agent=make_weaving_agent(harness=graph_harness),
            # The researcher's own harness: a graph-level harness would answer with its own
            # fake, and the measured confidence would belong to a different response.
            researcher_agent=make_researcher_agent(researcher_llm, harness=Harness(llm=researcher_llm)),
            coder_agent=make_coder_agent(harness=graph_harness),
            analyst_agent=make_analyst_agent(harness=graph_harness),
            critic_agent=make_critic_agent(FakeLLMPort(_CRITIC)),
            formatter_agent=make_formatter_agent(FakeLLMPort(_formatter_json(_SUMMARY))),
        ),
        harness=graph_harness,
        checkpointer=make_graph_checkpointer(),
    )
    _save, _forget, port, hitl, _handler = make_memory_hitl_stack()
    return IntentService(
        graph,  # type: ignore[arg-type]
        session_service=_FakeSessionService(),  # type: ignore[arg-type]
        hitl_service=hitl,  # type: ignore[arg-type]
        memory_port=port,  # type: ignore[arg-type]
        dialog_turn_store=FakeDialogTurnStore(),  # type: ignore[arg-type]
    )


def _agents_that_sent(logs: Iterable[dict[str, object]]) -> list[str]:
    calls = [entry for entry in logs if entry.get("event") == "harness.llm_call"]
    for entry in calls:
        assert entry.get("attempt") == 1, f"a healthy turn must not retry: {entry}"
    return [str(entry.get("agent")) for entry in calls]


async def _healthy_turn(*, worker_confidence: float) -> list[dict[str, object]]:
    service = _build_service(worker_confidence=worker_confidence)
    with capture_logs() as logs:
        await service.process(
            text="что ты умеешь?",
            thread_id="thread-budget",
            task_id=f"task-budget-{worker_confidence}",
            user_id=_USER,
            org_id=_ORG,
        )
    return [dict(entry) for entry in logs]


#: (scenario, worker confidence, the exact route the row spends, who wrote the answer).
_SCENARIOS: Final = (
    ("draft_is_the_answer", 1.0, ("intent_classifier", "researcher"), "render"),
    ("judge_turn", 0.6, ("intent_classifier", "researcher", "critic", "formatter"), "llm"),
)


def test_the_measurement_is_taken_under_shadow() -> None:
    """A truncated turn would report the ceiling back; refuse to measure one."""
    assert policy.shipped_policy().budgets.enforcement == "shadow", (
        "T-R1a must measure the healthy path; under enforce the guard cuts it and the "
        "call count becomes the ceiling, not the path (D10 owns the transition)"
    )


@pytest.mark.integration()
@pytest.mark.asyncio()
@pytest.mark.parametrize(
    "scenario,worker_confidence,route,writer",
    _SCENARIOS,
    ids=[case[0] for case in _SCENARIOS],
)
async def test_the_row_ceiling_covers_the_healthy_path(
    scenario: str,
    worker_confidence: float,
    route: tuple[str, ...],
    writer: str,
) -> None:
    """D11: ``max_llm_calls`` must be at least what the healthy path spends."""
    logs = await _healthy_turn(worker_confidence=worker_confidence)
    agents = _agents_that_sent(logs)

    assert tuple(agents) == route, f"{scenario}: the healthy route moved — actual {agents}"
    events = [str(entry.get("event")) for entry in logs]
    if writer == "render":
        fast_path = [entry for entry in logs if entry.get("event") == "formatter.fast_path"]
        assert fast_path, (
            f"{scenario}: a two-call route is only honest if the writer rendered the draft "
            f"instead of calling the model (formatter.fast_path); events={sorted(set(events))}"
        )
        assert fast_path[0].get("formatter_mode") == "deterministic"
        assert "formatter" not in agents, f"{scenario}: the writer must not send a request here"
    else:
        assert "formatter" in agents, f"{scenario}: the model-composed answer needs a writer call"

    row = policy.shipped_policy().intents[_ROW]
    assert len(agents) <= row.max_llm_calls, (
        f"{scenario}: the healthy path spends {len(agents)} calls ({', '.join(agents)}) but "
        f"{_ROW}.max_llm_calls is {row.max_llm_calls}. Under shadow this is invisible; under "
        "enforce the writer is refused and the turn ends in a deterministic answer (D7/D11)."
    )


def test_the_judge_turn_is_the_expense_the_ceiling_must_afford() -> None:
    """The ceiling is sized by the expensive healthy route, not by the cheap one."""
    routes = {case[0]: case[2] for case in _SCENARIOS}
    assert "critic" in routes["judge_turn"]
    assert len(routes["judge_turn"]) > len(routes["draft_is_the_answer"]), (
        "the judge turn must cost strictly more; otherwise the two repros collapsed and "
        "T-R1a no longer proves the ceiling covers a judged answer"
    )


def test_the_measured_route_is_not_silently_shorter_than_the_writer_contract() -> None:
    """A ``formatter`` writer row must be able to *write*: the ceiling covers the LLM path.

    The pass path happens to render deterministically; the row's writer is still the
    Formatter, and a judged turn exercises its request. A ceiling below that route would
    make the writer contract unreachable — which is exactly the defect D11 fixes.
    """
    row = policy.shipped_policy().intents[_ROW]
    assert row.writer == "formatter"
    assert row.max_llm_calls >= len(_SCENARIOS[1][2])


# --- latency axis (D10, 2026-11-26) -------------------------------------------------
#
# The numbers are a *fixture*, not a constant in this file: they were taken by
# ``scripts/measure_intent_latency.py`` from cache-free captures, and each one records the
# series it came from. A row's budget is compared with the sum of the p95 of the nodes its
# healthy path spends — the row's own classifier p95 where the capture is per-row, because
# the capability prompt is shorter than the social one and one global number would either
# hide the overrun or invent one.

_LATENCY_FIXTURE = REPO_ROOT / "tests/golden/fixtures/turn_latency_p95_2026-11-26.json"
_LATENCY: Final[dict[str, Any]] = cast("dict[str, Any]", json.loads(_LATENCY_FIXTURE.read_text(encoding="utf-8")))
_NODES: Final[dict[str, dict[str, float]]] = _LATENCY["nodes"]
_ROW_PATHS: Final[dict[str, list[str]]] = {str(name): list(row["path"]) for name, row in _LATENCY["rows"].items()}
#: Rows whose fixture entry also names the expensive (judged) route, not just the pass path.
_JUDGED: Final[dict[str, dict[str, Any]]] = {
    str(name): cast("dict[str, Any]", entry) for name, entry in _LATENCY["rows"].items() if "judged_path" in entry
}
#: Rows with a writer that this capture cannot measure at all — declared, not omitted.
_UNMEASURED: Final[dict[str, dict[str, str]]] = cast("dict[str, dict[str, str]]", _LATENCY["unmeasured"])


def test_the_latency_fixture_is_a_cache_free_measurement() -> None:
    """A capture through the gateway cache is the cache's p95 (29 ms vs 1220), not the model's."""
    assert "no-cache" in str(_LATENCY["cache_bypass"]).lower()
    assert int(_LATENCY["turns"]) > 0
    for name, node in _NODES.items():
        assert node["samples"] >= 30, f"{name}: a p95 on fewer than 30 samples is noise"
        assert node["p50_ms"] <= node["p95_ms"] <= node["max_ms"], f"{name}: the percentiles disagree"


def test_every_measured_row_is_a_row_of_the_shipped_table() -> None:
    """A fixture for a row that no longer exists would silently stop gating anything."""
    rows = policy.shipped_policy().intents

    assert _ROW_PATHS, "the latency fixture must name at least one row"
    assert set(_ROW_PATHS) <= set(rows), f"unknown rows in the fixture: {sorted(set(_ROW_PATHS) - set(rows))}"


@pytest.mark.parametrize("row_name", sorted(_ROW_PATHS))
def test_the_row_latency_budget_covers_its_measured_healthy_path(row_name: str) -> None:
    """T-R1a (latency): ``latency_budget_ms >= Σ p95`` of the row's healthy nodes."""
    path = _ROW_PATHS[row_name]
    row = policy.shipped_policy().intents[row_name]
    total = sum(_NODES[node]["p95_ms"] for node in path)

    assert row.latency_budget_ms >= total, (
        f"{row_name}: the healthy path costs {total:.0f} ms at p95 "
        f"({' + '.join(path)}) but latency_budget_ms is {row.latency_budget_ms}. Under "
        "shadow this is invisible; the row is unreachable by construction (D11 on the call "
        "axis, D10 here)."
    )


def test_every_writer_row_is_either_measured_or_declared_unmeasured() -> None:
    """No row with a writer may be silently absent from the latency axis.

    Before this test the fixture named four rows out of six that own a writer: the two that
    were missing (`tool_execution`, `multi_step_workflow`) simply were not parametrized, so
    the axis reported green for a table it had never looked at — the same "no samples reads
    as no problem" defect the measurement tool was fixed for. A row is now either measured
    or it carries a written reason and an owner.
    """
    rows = policy.shipped_policy().intents
    writer_rows = {name for name, row in rows.items() if row.writer is not None}
    covered = set(_ROW_PATHS) | set(_UNMEASURED)

    assert writer_rows - covered == set(), (
        f"rows with a writer and no latency evidence: {sorted(writer_rows - covered)} — add a "
        "measured path or an `unmeasured` entry with a reason, do not leave them unlisted"
    )
    assert covered - writer_rows == set(), (
        f"the fixture measures rows that no longer own a writer: {sorted(covered - writer_rows)} "
        "(either the writer contract moved or the fixture is stale)"
    )
    for name, entry in _UNMEASURED.items():
        assert str(entry.get("why", "")).strip(), f"{name}: an unmeasured row needs a reason, not a blank"
        assert str(entry.get("owner", "")).strip(), f"{name}: an unmeasured row needs an owner (what closes it)"


def test_the_judged_route_is_recorded_and_its_gap_cannot_disappear() -> None:
    """The pass path is cheaper than the judged one; the fixture must say so with numbers.

    ``capability_discovery`` honestly passes the measured-path test at 3395 ms against 3500.
    A judged turn replaces the deterministic render with a writer request and adds a Critic
    call. That call exists nowhere in the natural captures — the ``critic`` node there is the
    8 ms passthrough — so it was measured on a **forced** series (``judged-turn=0.6``) and is
    recorded as ``critic_judge``. While the row does not cover the judged p95 the fixture
    keeps a written ``judged_path_gap``; when the budget is raised to cover it, the entry must
    lose the gap text in the same change — the assertion is two-sided, so the record can
    neither outlive the defect nor be deleted while the defect is still there.
    """
    assert _JUDGED, "at least one row must declare its judged route"
    for name, entry in _JUDGED.items():
        path = [str(node) for node in entry["judged_path"]]
        total = sum(_NODES[node]["p95_ms"] for node in path)
        assert round(total, 1) == entry["judged_path_p95_ms"], (
            f"{name}: judged_path_p95_ms is {entry['judged_path_p95_ms']} but the fixture's own "
            f"p95 sum is {total:.1f} ({' + '.join(path)})"
        )
        judged_series = str(_LATENCY["judged_series"]).split()[0]
        for node in path:
            assert _NODES[node]["samples"] >= 30, f"{name}: {node} rests on fewer than 30 samples"
            measured_on = str(_NODES[node]["measured_on"])
            assert measured_on.startswith(judged_series), (
                f"{name}: {node} was not measured on the forced judged series ({judged_series}) — "
                "the natural captures contain the 8 ms passthrough, not the judged call"
            )
        assert "critic_judge" in path, (
            f"{name}: the judged route must account for the judge; measuring it as the "
            "passthrough would repeat the «cache p95 is the model p95» mistake (D10-ка)"
        )
        row = policy.shipped_policy().intents[name]
        if row.latency_budget_ms < round(total, 1):
            assert str(entry.get("judged_path_gap", "")).strip(), (
                f"{name}: the judged route costs at least {total:.0f} ms but the row is "
                f"{row.latency_budget_ms} ms — that gap has to be written down, not left implicit"
            )
            decision = cast("dict[str, Any]", entry.get("judged_route_decision") or {})
            assert str(decision.get("decided_at", "")).strip(), (
                f"{name}: a known gap needs a dated decision, otherwise it reads as an unnoticed bug"
            )
            assert str(decision.get("decision", "")).strip(), f"{name}: the decision needs a name"
            assert str(decision.get("why", "")).strip(), f"{name}: «accepted» without a reason is how a defect becomes folklore"
        else:
            assert "judged_path_gap" not in entry, (
                f"{name}: the row now covers the judged route ({total:.0f} ms ≤ "
                f"{row.latency_budget_ms} ms) — delete `judged_path_gap`, the record is closed"
            )
            assert "judged_route_decision" not in entry, (
                f"{name}: the accepted-risk decision belongs to the gap it accepted — a raised "
                "budget closes both, it does not leave a dated excuse behind"
            )


# --- revision axis (2026-11-26) ------------------------------------------------------
#
# `budgets.max_revisions` is live from 2026-11-26: `intent_hitl_flow.max_quality_revisions()`
# returns `min(policy, MAX_QUALITY_REVISIONS)` and bounds the Critic loop. A revision is not
# free — it re-runs the worker and the Critic (`nodes.route_after_critic` → `quality_revision`
# → worker → Critic) — so a row is sized by its healthy path **plus** that pair. The healthy
# upper bound has no code-readable source; it is recorded per row in the fixture with the
# evidence for each number, and a row that cannot cover it must carry a dated owner decision
# instead of a silently smaller ceiling (the `judged_path_gap` pattern, one axis over).

_CALLS_FIXTURE = REPO_ROOT / "tests" / "contract" / "fixtures" / "turn_healthy_calls.json"
_CALLS: Final[dict[str, Any]] = cast("dict[str, Any]", json.loads(_CALLS_FIXTURE.read_text(encoding="utf-8")))
_CALL_ROWS: Final[dict[str, dict[str, Any]]] = cast("dict[str, dict[str, Any]]", _CALLS["rows"])
_CALL_COMPONENTS: Final = ("intent", "continuation", "worker", "critic", "writer")


def _healthy_calls(entry: dict[str, Any]) -> int:
    components = cast("dict[str, int]", entry["components"])
    return sum(int(components[name]) for name in _CALL_COMPONENTS)


def _bound() -> int:
    """The revision bound the product really enforces (one accessor, not a copy)."""
    return max_quality_revisions()


def _revision_bound(entry: dict[str, Any]) -> int:
    return _healthy_calls(entry) + int(_CALLS["revision_calls"]) * _bound()


def test_every_row_that_can_reach_the_revision_loop_is_listed() -> None:
    """A worker-strategy row can be sent to `quality_revision`; silence is not a verdict."""
    rows = policy.shipped_policy().intents
    revisable = {name for name, row in rows.items() if row.strategy in WORKER_STRATEGIES}

    assert revisable == set(_CALL_ROWS), (
        f"rows that can reach the revision loop and are not recorded: {sorted(revisable - set(_CALL_ROWS))}; "
        f"recorded rows that cannot: {sorted(set(_CALL_ROWS) - revisable)} — a new worker row must "
        "be sized here, not slip past the axis"
    )


def test_the_recorded_healthy_path_is_arithmetic_and_matches_the_row() -> None:
    """The bound is the sum of named calls, and the components agree with the table."""
    rows = policy.shipped_policy().intents
    for name, entry in _CALL_ROWS.items():
        components = cast("dict[str, int]", entry["components"])
        assert set(components) == set(_CALL_COMPONENTS), f"{name}: components {sorted(components)}"
        assert all(int(value) >= 0 for value in components.values()), f"{name}: negative call count"
        assert int(components["intent"]) == 1, (
            f"{name}: the classifier labels every turn, so intent is 1 — a 0 here would size the row as if the label were free"
        )
        assert int(components["worker"]) >= 1, f"{name}: a worker-strategy row spends its worker"
        row = rows[name]
        assert (int(components["writer"]) > 0) is (row.writer is not None), (
            f"{name}: writer component {components['writer']} disagrees with the row's writer {row.writer!r}"
        )
        assert str(entry.get("source", "")).strip(), f"{name}: a number without a source is a guess"
        assert str(entry.get("evidence", "")) in {"measured", "derived"}, (
            f"{name}: evidence must say 'measured' or 'derived' — an unlabelled number reads as a measurement"
        )


@pytest.mark.parametrize("row_name", sorted(_CALL_ROWS))
def test_the_row_ceiling_covers_its_healthy_path_plus_one_revision(row_name: str) -> None:
    """``max_llm_calls >= healthy + 2 × revisions``, or a dated owner decision why not."""
    row = policy.shipped_policy().intents[row_name]
    entry = _CALL_ROWS[row_name]
    bound = _revision_bound(entry)
    decision = cast("dict[str, Any]", entry.get("decision") or {})

    if decision:
        assert row.max_llm_calls < bound, (
            f"{row_name}: the row now covers the revision ({row.max_llm_calls} ≥ {bound}) — delete "
            "the decision, a record that survives its own fix teaches the next reader to ignore it"
        )
        assert str(decision.get("date", "")).strip(), f"{row_name}: a decision needs a date"
        assert str(decision.get("decision", "")).strip(), f"{row_name}: the decision needs a name"
        assert str(decision.get("reason", "")).strip(), f"{row_name}: «accepted» without a reason is folklore"
        assert str(decision.get("owner", "")).strip(), f"{row_name}: a decision needs an owner"
        return

    assert row.max_llm_calls >= bound, (
        f"{row_name}: the healthy path spends {_healthy_calls(entry)} calls and one revision adds "
        f"{_CALLS['revision_calls']} (worker + critic), so the row needs {bound}, but max_llm_calls "
        f"is {row.max_llm_calls}. Under shadow this is invisible; under enforce the revision runs "
        "out of budget mid-loop and the turn answers with the exhaustion writer instead of the "
        "revised answer (§3.2.7 п.9)."
    )


def test_the_bound_comes_from_the_accessor_not_a_copy() -> None:
    """A hardcoded 1 here would pass today and lie the moment the knob or ceiling moves."""
    assert _bound() == max_quality_revisions()
    assert int(_CALLS["revision_calls"]) == 2, (
        "a revision re-runs exactly the worker and the Critic (nodes.route_after_critic → "
        "quality_revision → worker → critic); a different number must come with a code change"
    )
    assert int(_CALLS["revision_calls"]) * _bound() >= 2, (
        "with zero revisions the axis is vacuous — the loop must still be able to run"
    )
