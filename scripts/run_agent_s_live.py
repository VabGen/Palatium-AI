# scripts/run_agent_s_live.py

"""Agent-S live baseline: real graph + real LLM over the frozen S fixtures.

What is real: the production graph (``build_scenario_stack``), the production MCP tool
descriptors, the production tool-selection resolver and the production prompt path.
What is replayed: SED transport only (``scripts/edms_s_fixture_registry.py`` over
``tests/fixtures/edms_s/sed_payloads.json``). No live SED, no secrets, no product branch.

Output: one ``STrajectory`` per case per run, graded by ``palatium_ai.domain.mcp.agent_s_eval``.
Dev (S1–S40) is reported case-by-case; test (S41–S60) is reported as aggregates only.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import sys
import time

from pathlib import Path
from typing import TYPE_CHECKING, Any

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from edms_s_fixture_registry import FixtureBook, FixtureMcpRegistry, tool_sequence  # noqa: E402
from scenario_observe import HopLogCapture, HopSample, run_turn  # noqa: E402
from scenario_ports import CallLedger  # noqa: E402
from scenario_stack import build_scenario_stack, configure_logging, load_env_file, pin_tier_model  # noqa: E402

from palatium_ai.domain.mcp.agent_s_eval import (  # noqa: E402
    DEV_CASES,
    TEST_CASES,
    AgentSCase,
    SGradeResult,
    STrajectory,
    STurn,
    grade_case,
    select_cases,
    trajectory_from_mapping,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from palatium_ai.application.orchestration.policy import ToolSelectionBudget, TurnPolicy
    from palatium_ai.core.config.settings import Settings

DEFAULT_USER = "Vabishchevich_H"
TRAJECTORIES_ROOT = Path("artifacts/agent_s/live")
SUMMARY_PATH = Path("artifacts/agent_s/baseline.json")
DEV_IDS = frozenset(case.case_id for case in DEV_CASES)
TEST_IDS = frozenset(case.case_id for case in TEST_CASES)

#: Per-case wall clock guard: one slow gateway answer must not stall the whole run.
CASE_TIMEOUT_SECONDS = 240.0


class SoftHopLogCapture(HopLogCapture):
    """The S runner needs token counts; a missing hop record must not abort the case."""

    def require_json_logs(self) -> None:
        return


def _prepare_settings(env_file: Path, *, bounded: bool = False, tier_model: str | None = None) -> Settings:
    os.environ["LOG_JSON"] = "1"
    os.environ["RESPONSE_CACHE_ENABLED"] = "false"
    # Never let a scenario dial a live SED from env: the fixture registry is the only server.
    os.environ.setdefault("MCP_SERVERS", "")
    # Harness-only switch (Task S1): the bounded loop is enabled *for this process* and
    # for nothing else — no config file, no env template, no product default changes.
    os.environ["ORCHESTRATION_BOUNDED_TOOL_SELECTION"] = "true" if bounded else "false"
    loaded = load_env_file(env_file)
    # Harness-only tier pin (owner decision 5): inside this process, never exported.
    pin_tier_model(tier_model)
    print(
        f"env: {env_file.name} supplied {len(loaded)} missing key(s); "
        f"LOG_JSON=1, RESPONSE_CACHE_ENABLED=false, bounded={'true' if bounded else 'false'}",
        file=sys.stderr,
    )
    from palatium_ai.core.config.settings import Settings

    settings = Settings()
    print(
        f"harness: settings.orchestration.bounded_tool_selection={settings.orchestration.bounded_tool_selection}",
        file=sys.stderr,
    )
    configure_logging(settings)
    return settings


class TraceCollector(logging.Handler):
    """Collects the loop's own records per turn, cross-checked with ``agent.turn.trace``.

    ADR 0033 says the loop's stop reason travels to ``agent.turn.trace`` through a
    contextvar. In this harness the worker runs inside ``asyncio.gather`` (its own task
    context), so a ``ContextVar.set`` there never reaches the parent — the trace payload
    comes back without ``tool_selection_*``. Rather than touching product code, the
    harness reads the loop's own ``researcher.bounded_loop.*`` events (same values, same
    turn id) and reports which source each number came from.
    """

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.by_task: dict[str, dict[str, object]] = {}
        self.loop_by_turn: dict[str, dict[str, object]] = {}
        self.retries: dict[str, int] = {}
        self.skips: dict[str, int] = {}

    def emit(self, record: logging.LogRecord) -> None:
        payload = _payload(record)
        if payload is None:
            return
        event = payload.get("event")
        turn_id = str(payload.get("turn_id") or payload.get("task_id") or "").strip()
        if event == "agent.turn.trace":
            if turn_id:
                self.by_task[turn_id] = payload
            return
        if event == "researcher.bounded_loop.stopped":
            if turn_id:
                self.loop_by_turn[turn_id] = payload
            return
        if event == "researcher.bounded_loop.verifier_retry":
            if turn_id:
                self.retries[turn_id] = self.retries.get(turn_id, 0) + 1
            return
        if event == "researcher.bounded_loop.skipped":
            reason = str(payload.get("reason") or "unknown")
            kind = str(payload.get("task_kind") or "")
            key = f"{reason}|{kind}" if kind else reason
            self.skips[key] = self.skips.get(key, 0) + 1

    def for_task(self, task_id: str) -> dict[str, object]:
        trace = dict(self.by_task.get(task_id, {}))
        if not trace.get("tool_selection_stop"):
            loop = self.loop_by_turn.get(task_id)
            if loop:
                trace["tool_selection_stop"] = loop.get("stop_reason")
                trace["tool_selection_hops"] = loop.get("hops")
                trace["tool_selection_llm_calls"] = loop.get("llm_calls")
                trace["tool_selection_tokens"] = loop.get("tokens")
                trace["tool_selection_rejection"] = loop.get("rejection") or ""
                trace["tool_selection_source"] = "loop_log"
        retries = self.retries.get(task_id, 0)
        if retries:
            trace["loop_verifier_retries"] = retries
        return trace


def _payload(record: logging.LogRecord) -> dict[str, Any] | None:
    raw = record.msg
    if isinstance(raw, dict):
        return dict(raw)
    try:
        text = record.getMessage()
    except TypeError, ValueError:
        return None
    if not text.lstrip().startswith("{"):
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _tokens(observation: object) -> int:
    hops = getattr(observation, "hops", None)
    if isinstance(hops, HopSample):
        return hops.token_total
    return 0


def _answer(observation: object) -> str:
    return str(getattr(observation, "answer_text", "") or "")


async def _tool_approvals(store: object, thread_id: str) -> tuple[str, ...]:
    """Card ids the product minted for write-tool approval on this thread (never inferred)."""
    lister = getattr(store, "list_cards", None)
    if lister is None:
        return ()
    cards = await lister()
    return tuple(
        str(card.card_id)
        for card in cards
        if getattr(card, "thread_id", None) == thread_id and getattr(card, "purpose", "") == "mcp_tool_approval"
    )


async def _run_case(
    *,
    case: AgentSCase,
    run_index: int,
    stack: Any,
    registry: FixtureMcpRegistry,
    capture: HopLogCapture,
    collector: TraceCollector,
) -> tuple[STrajectory, list[object], list[dict[str, object]]]:
    registry.bind_case(case)
    thread_id = f"agent-s-{case.case_id}-r{run_index}"
    turns: list[STurn] = []
    observations: list[object] = []
    traces: list[dict[str, object]] = []
    approvals: list[str] = []
    before = len(registry.calls)
    for index, text in enumerate(case.turns, start=1):
        task_id = f"agent-s-{case.case_id}-r{run_index}-t{index}"
        observation = await run_turn(
            stack.service,
            text=text,
            thread_id=thread_id,
            task_id=task_id,
            user_id=stack.user_id,
            org_id=stack.org_id,
            capture=capture,
            scenario_id=case.case_id,
            turn_index=index,
        )
        observations.append(observation)
        traces.append(collector.for_task(task_id))
        approvals.extend(await _tool_approvals(stack.hitl_cards, thread_id))
        served = tool_sequence(registry.calls[before:])
        before = len(registry.calls)
        turns.append(STurn(role="user", text=text))
        turns.append(STurn(role="assistant", text=_answer(observation), tools=served))
    trajectory = STrajectory(
        case_id=case.case_id,
        turns=tuple(turns),
        observed_ids=frozenset(registry.observed_ids),
        hitl_cards=tuple(dict.fromkeys(approvals)),
        calls=len(registry.calls),
        tokens=sum(_tokens(observation) for observation in observations),
    )
    return trajectory, observations, traces


def _trajectory_payload(trajectory: STrajectory) -> dict[str, object]:
    return {
        "case_id": trajectory.case_id,
        "turns": [{"role": turn.role, "text": turn.text, "tools": list(turn.tools)} for turn in trajectory.turns],
        "observed_ids": sorted(trajectory.observed_ids),
        "hitl_cards": list(trajectory.hitl_cards),
        "calls": trajectory.calls,
        "tokens": trajectory.tokens,
    }


def _render_dev_table(results: Sequence[tuple[AgentSCase, SGradeResult]]) -> str:
    lines = ["| # | исход | вызовов | лишних | токенов | причины |", "|---|---|---|---|---|---|"]
    for case, result in results:
        reasons = ", ".join(result.reasons) if result.reasons else "—"
        lines.append(
            f"| {case.case_id} | {'GREEN' if result.ok else 'RED'} | {result.calls} | {result.extra_calls} | — | {reasons} |"
        )
    return "\n".join(lines)


def _aggregate(
    results: Sequence[SGradeResult],
    *,
    tokens: int,
    turns: int = 0,
    traces: Sequence[dict[str, object]] = (),
    skips: dict[str, int] | None = None,
) -> dict[str, object]:
    cases = len(results)
    green = sum(1 for result in results if result.ok)
    selection_ok = sum(1 for result in results if not any(r.startswith("tool_not_allowed") for r in result.reasons))
    reasons = _reason_histogram(results)
    payload: dict[str, object] = {
        "cases": cases,
        "green": green,
        "green_share": round(green / cases, 4) if cases else 0.0,
        "tool_selection_ok": selection_ok,
        "got_schema_tool_not_allowed": any(
            reason.startswith("tool_not_allowed") for result in results for reason in result.reasons
        ),
        "total_calls": sum(result.calls for result in results),
        "extra_calls": sum(result.extra_calls for result in results),
        "total_tokens": tokens,
        "tokens_per_turn": round(tokens / turns, 2) if turns else 0.0,
        "turns": turns,
        "invented_ids": sum(len(result.invented_ids) for result in results),
        "hitl_violations": sum(1 for result in results if result.hitl_violation),
        "missing_tool_chain": reasons.get("missing_tool_chain", 0),
        "missing_cite": reasons.get("missing_cite", 0),
        "reason_histogram": reasons,
    }
    payload.update(_bounded_aggregate(traces, skips))
    return payload


def _int_field(trace: dict[str, object], key: str) -> int:
    """Read one numeric trace field; missing or malformed reads as zero, never as a crash."""
    value = trace.get(key)
    return value if isinstance(value, int) else 0


def _bounded_aggregate(
    traces: Sequence[dict[str, object]],
    skips: dict[str, int] | None = None,
) -> dict[str, object]:
    """Loop metadata from the product's own turn trace (empty when no loop ran)."""
    ran = [trace for trace in traces if trace.get("tool_selection_stop")]
    stops: dict[str, int] = {}
    verdicts: dict[str, int] = {}
    rejections: dict[str, int] = {}
    for trace in ran:
        stop = str(trace.get("tool_selection_stop") or "unknown")
        stops[stop] = stops.get(stop, 0) + 1
        verdict = str(trace.get("tool_selection_verdict") or "")
        if verdict:
            verdicts[verdict] = verdicts.get(verdict, 0) + 1
        rejection = str(trace.get("tool_selection_rejection") or "")
        if rejection:
            rejections[rejection] = rejections.get(rejection, 0) + 1
    return {
        "loop_turns": len(ran),
        "loop_stop_reasons": dict(sorted(stops.items(), key=lambda item: item[1], reverse=True)),
        "loop_verdicts": dict(sorted(verdicts.items(), key=lambda item: item[1], reverse=True)),
        "loop_rejections": dict(sorted(rejections.items(), key=lambda item: item[1], reverse=True)),
        "loop_hops": sum(_int_field(trace, "tool_selection_hops") for trace in ran),
        "loop_llm_calls": sum(_int_field(trace, "tool_selection_llm_calls") for trace in ran),
        "loop_tokens": sum(_int_field(trace, "tool_selection_tokens") for trace in ran),
        "loop_verifier_retries": sum(_int_field(trace, "loop_verifier_retries") for trace in ran),
        #: How many loop records the product's own turn trace carried (0 = contextvar loss).
        "loop_trace_carry": sum(1 for trace in ran if trace.get("tool_selection_source") != "loop_log"),
        "loop_skips": dict(sorted((skips or {}).items(), key=lambda item: item[1], reverse=True)),
    }


def _reason_histogram(results: Sequence[SGradeResult]) -> dict[str, int]:
    histogram: dict[str, int] = {}
    for result in results:
        for reason in result.reasons:
            key = reason.split(":", 1)[0]
            histogram[key] = histogram.get(key, 0) + 1
    return dict(sorted(histogram.items(), key=lambda item: item[1], reverse=True))


def _merge(out: Path, summary: Path, *, runs: int) -> int:
    """Re-grade recorded trajectories (no LLM) so chunked runs still yield one baseline."""
    by_case: dict[str, list[tuple[Path, STrajectory]]] = {}
    for case in DEV_CASES + TEST_CASES:
        files = sorted((out / case.case_id).glob("run_*.json"))
        if files:
            by_case[case.case_id] = [
                (path, trajectory_from_mapping(json.loads(path.read_text(encoding="utf-8")))) for path in files
            ]
    if not by_case:
        print(f"no trajectories under {out}", file=sys.stderr)
        return 2

    dev_rows: list[tuple[AgentSCase, SGradeResult, int]] = []
    test_results: list[SGradeResult] = []
    dev_tokens = test_tokens = 0
    dev_turns = test_turns = 0
    for case in DEV_CASES + TEST_CASES:
        for _path, trajectory in by_case.get(case.case_id, []):
            result = grade_case(case, trajectory)
            if case.case_id in DEV_IDS:
                dev_rows.append((case, result, trajectory.tokens))
                dev_tokens += trajectory.tokens
                dev_turns += len(case.turns)
            else:
                test_results.append(result)
                test_tokens += trajectory.tokens
                test_turns += len(case.turns)

    dev_agg = _aggregate([result for _, result, _tokens in dev_rows], tokens=dev_tokens, turns=dev_turns)
    test_agg = _aggregate(test_results, tokens=test_tokens, turns=test_turns)
    grouped: dict[str, list[tuple[SGradeResult, int]]] = {}
    for case, result, tokens in dev_rows:
        grouped.setdefault(case.case_id, []).append((result, tokens))
    dev_by_case = [
        {
            "case_id": case_id,
            "runs": len(rows),
            "green": sum(1 for result, _tokens in rows if result.ok),
            "calls": sum(result.calls for result, _tokens in rows),
            "extra_calls": sum(result.extra_calls for result, _tokens in rows),
            "tokens": sum(tokens for _result, tokens in rows),
            "reasons": _reason_histogram([result for result, _tokens in rows]),
        }
        for case_id, rows in grouped.items()
    ]
    payload = {
        "mode": "merge",
        "runs": runs,
        "dev": dev_agg,
        "test_aggregate_only": test_agg if test_results else "not run",
        "dev_by_case": dev_by_case,
        "dev_cases": [
            {
                "case_id": case.case_id,
                "ok": result.ok,
                "reasons": list(result.reasons),
                "calls": result.calls,
                "extra_calls": result.extra_calls,
                "calls_tokens": tokens,
                "tools": list(result.tools),
            }
            for case, result, tokens in dev_rows
        ],
    }
    summary.parent.mkdir(parents=True, exist_ok=True)
    summary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(_render_dev_table([(case, result) for case, result, _tokens in dev_rows]))
    print(json.dumps({"dev": dev_agg, "test_aggregate_only": test_agg}, ensure_ascii=False, indent=2))
    print(f"wrote {summary}", file=sys.stderr)
    return 0


async def _measure_menu(registry: FixtureMcpRegistry) -> dict[str, object]:
    """Size of the closed menu the loop shows the model: names + descriptions, no schemas."""
    from palatium_ai.application.services.mcp_capabilities import MCPCapabilityIndex
    from palatium_ai.domain.mcp.bounded_selection import ToolCandidate, candidate_menu, dedupe_candidates

    index = MCPCapabilityIndex(registry)
    bindings = await index.discover()
    raw = [
        ToolCandidate(server=binding.server_name, tool=binding.tool_name, description=binding.description)
        for binding in bindings
        if binding.side_effect == "read" and not binding.requires_hitl
    ]
    enriched: list[ToolCandidate] = []
    schema_chars = 0
    for candidate in dedupe_candidates(raw):
        descriptor = await registry.get_tool(candidate.server, candidate.tool)
        names: tuple[str, ...] = ()
        if descriptor is not None:
            properties = descriptor.input_schema.get("properties")
            names = tuple(str(key) for key in properties) if isinstance(properties, dict) else ()
            schema_chars += len(json.dumps(descriptor.input_schema, ensure_ascii=False))
        enriched.append(
            ToolCandidate(
                server=candidate.server,
                tool=candidate.tool,
                description=candidate.description,
                property_names=names,
            )
        )
    menu = candidate_menu(enriched)
    return {
        "tools": len(enriched),
        "menu_chars": len(menu),
        "menu_approx_tokens": round(len(menu) / 4),
        "schema_chars": schema_chars,
    }


@contextlib.contextmanager
def _expand_loop_intents(kinds: Sequence[str]) -> Iterator[None]:
    """Harness-only: grant the shipped ``knowledge_request`` loop allowance to more intents.

    Task S1 asks whether the loop is reachable for EDMS questions at all; today the YAML
    table grants a budget to ``knowledge_request`` only. Patching the two module-level
    names the worker actually calls reuses *the shipped* budget values (hops/calls/tokens),
    so the arm can start without touching ``policy.yaml``. Nothing is written anywhere:
    the patch lives and dies with this process.
    """
    if not kinds:
        yield
        return
    from palatium_ai.application.agents.researcher import bounded_loop
    from palatium_ai.application.orchestration.policy import tool_selection_budget, turn_policy_with_tool_loop
    from palatium_ai.domain.types.axes import TaskKind

    wanted = frozenset(kinds)
    original_budget = tool_selection_budget
    original_row = turn_policy_with_tool_loop
    base_budget = original_budget("knowledge_request")
    if base_budget is None:
        raise SystemExit("policy grants no knowledge_request loop budget: nothing to reuse")

    def patched_budget(task_kind: TaskKind) -> ToolSelectionBudget | None:
        return base_budget if task_kind in wanted else original_budget(task_kind)

    def patched_row(task_kind: TaskKind) -> TurnPolicy | None:
        if task_kind in wanted:
            return original_row("knowledge_request")
        return original_row(task_kind)

    # The worker resolves both names through the module globals it imported them into,
    # so the patch has to land on ``bounded_loop``, not on ``policy``.
    namespace = vars(bounded_loop)
    namespace["tool_selection_budget"] = patched_budget
    namespace["turn_policy_with_tool_loop"] = patched_row
    print(f"harness: loop budget expanded to {sorted(wanted)} (process-local)", file=sys.stderr)
    try:
        yield
    finally:
        namespace["tool_selection_budget"] = original_budget
        namespace["turn_policy_with_tool_loop"] = original_row


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=5, help="Runs per case (default 5)")
    parser.add_argument("--cases", nargs="*", default=None, help="Subset, e.g. S1 S5")
    parser.add_argument("--include-test", action="store_true", help="Also run S41–S60 (aggregates only)")
    parser.add_argument("--test-only", action="store_true", help="Run only S41–S60 (aggregates only)")
    parser.add_argument("--env-file", type=Path, default=Path("env/.env"))
    parser.add_argument(
        "--tier-model",
        default=None,
        help="Pin every LLM tier to this gateway alias inside this process (e.g. tier-frontier)",
    )
    parser.add_argument("--out", type=Path, default=TRAJECTORIES_ROOT)
    parser.add_argument("--summary", type=Path, default=SUMMARY_PATH)
    parser.add_argument("--dry", action="store_true", help="Grade the empty trajectories (wiring check, no LLM)")
    parser.add_argument(
        "--bounded",
        action="store_true",
        help="Enable the bounded tool loop for THIS process only (ORCHESTRATION_BOUNDED_TOOL_SELECTION)",
    )
    parser.add_argument(
        "--expand-loop-intents",
        nargs="*",
        default=None,
        metavar="KIND",
        help="Harness-only: reuse the knowledge_request loop budget for these task kinds",
    )
    parser.add_argument(
        "--merge",
        action="store_true",
        help="No LLM: re-grade every trajectory under --out and write the baseline summary",
    )
    args = parser.parse_args(argv)

    if args.merge:
        return _merge(args.out, args.summary, runs=args.runs)

    cases = list(select_cases(args.cases, include_test=args.include_test or args.test_only))
    if args.test_only:
        cases = [case for case in cases if case.case_id in TEST_IDS]
    if not cases:
        print("no cases selected", file=sys.stderr)
        return 2

    if args.dry:
        payload = {
            "mode": "dry",
            "cases": len(cases),
            "note": "no LLM: trajectories are empty, every case is graded as red",
        }
        args.summary.parent.mkdir(parents=True, exist_ok=True)
        args.summary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(payload, ensure_ascii=False))
        return 0

    settings = _prepare_settings(args.env_file.resolve(), bounded=args.bounded, tier_model=args.tier_model)
    ledger = CallLedger()
    book = FixtureBook.load()
    registry = FixtureMcpRegistry(book=book)

    started = time.perf_counter()
    dev_results: list[tuple[AgentSCase, SGradeResult]] = []
    test_results: list[SGradeResult] = []
    dev_tokens = 0
    test_tokens = 0
    dev_turns = 0
    test_turns = 0
    dev_traces: list[dict[str, object]] = []
    test_traces: list[dict[str, object]] = []
    dev_case_traces: dict[str, list[dict[str, object]]] = {}
    menu: dict[str, object] = {}
    skips: dict[str, int] = {}

    async def run() -> None:
        nonlocal dev_tokens, test_tokens, dev_turns, test_turns, menu
        stack = await build_scenario_stack(
            settings,
            ledger=ledger,
            user_id=DEFAULT_USER,
            mcp_registry=registry,
        )
        capture = SoftHopLogCapture()
        collector = TraceCollector()
        root = logging.getLogger()
        root.addHandler(capture)
        root.addHandler(collector)
        menu = await _measure_menu(registry)
        print(f"harness: menu {menu}", file=sys.stderr)
        try:
            with _expand_loop_intents(args.expand_loop_intents or ()):
                for case in cases:
                    if case.case_id in TEST_IDS and not (args.include_test or args.test_only):
                        continue
                    for run_index in range(1, args.runs + 1):
                        print(f"→ {case.case_id} run {run_index}/{args.runs}", file=sys.stderr)
                        try:
                            trajectory, observations, traces = await asyncio.wait_for(
                                _run_case(
                                    case=case,
                                    run_index=run_index,
                                    stack=stack,
                                    registry=registry,
                                    capture=capture,
                                    collector=collector,
                                ),
                                timeout=CASE_TIMEOUT_SECONDS,
                            )
                        except TimeoutError:
                            print(f"  TIMEOUT after {CASE_TIMEOUT_SECONDS:.0f}s", file=sys.stderr)
                            continue
                        result = grade_case(case, trajectory)
                        is_test = case.case_id in TEST_IDS
                        if is_test:
                            # Test half stays sealed until the dev half is final: aggregate only,
                            # never a line-level reason in the runner output.
                            print(f"  TEST {'GREEN' if result.ok else 'RED'}", file=sys.stderr)
                        else:
                            loops = sum(1 for trace in traces if trace.get("tool_selection_stop"))
                            print(
                                f"  {'GREEN' if result.ok else 'RED'} "
                                f"tools={len(trajectory.tool_sequence)} tokens={trajectory.tokens} "
                                f"loops={loops}/{len(traces)} :: {'; '.join(result.reasons) or 'ok'}",
                                file=sys.stderr,
                            )
                        path_dir = args.out / case.case_id
                        path_dir.mkdir(parents=True, exist_ok=True)
                        (path_dir / f"run_{run_index}.json").write_text(
                            json.dumps(_trajectory_payload(trajectory), ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8",
                        )
                        if observations and not is_test:
                            print(f"  answer: {_answer(observations[-1])[:400]}", file=sys.stderr)
                        if case.case_id in DEV_IDS:
                            dev_results.append((case, result))
                            dev_tokens += trajectory.tokens
                            dev_turns += len(case.turns)
                            dev_traces.extend(traces)
                            dev_case_traces.setdefault(case.case_id, []).extend(traces)
                        else:
                            test_results.append(result)
                            test_tokens += trajectory.tokens
                            test_turns += len(case.turns)
                            test_traces.extend(traces)
        finally:
            skips.update(collector.skips)
            root.removeHandler(capture)
            root.removeHandler(collector)

    asyncio.run(run())

    elapsed = round(time.perf_counter() - started, 1)
    dev_agg = _aggregate(
        [result for _, result in dev_results], tokens=dev_tokens, turns=dev_turns, traces=dev_traces, skips=skips
    )
    test_agg = _aggregate(test_results, tokens=test_tokens, turns=test_turns, traces=test_traces)
    dev_by_case = [
        {
            "case_id": case_id,
            "loop_stop_reasons": _bounded_aggregate(traces)["loop_stop_reasons"],
        }
        for case_id, traces in dev_case_traces.items()
    ]
    payload = {
        "mode": "live",
        "runs": args.runs,
        "bounded": args.bounded,
        "loop_intents_expanded": list(args.expand_loop_intents or ()),
        "menu": menu,
        "elapsed_s": elapsed,
        "model": settings.llm.get_active_provider().get_default_model(),
        "provider": settings.llm.default_provider,
        "dev": dev_agg,
        "test_aggregate_only": test_agg if (args.include_test or args.test_only) else "not run",
        "dev_by_case": dev_by_case,
        "dev_cases": [
            {
                "case_id": case.case_id,
                "ok": result.ok,
                "reasons": list(result.reasons),
                "calls": result.calls,
                "extra_calls": result.extra_calls,
                "tools": list(result.tools),
            }
            for case, result in dev_results
        ],
    }
    args.summary.parent.mkdir(parents=True, exist_ok=True)
    args.summary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: payload[k] for k in ("runs", "elapsed_s", "dev", "test_aggregate_only")}, ensure_ascii=False, indent=2))
    print(f"wrote {args.summary}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
