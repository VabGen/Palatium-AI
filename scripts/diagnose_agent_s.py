# scripts/diagnose_agent_s.py

"""Agent-S Part 1: per-node diagnosis of the dev turns that never call a tool.

Read-only with respect to the product: the real graph, real agents, real classifier and
real resolver run unchanged. The harness only *observes*: after each turn it reads the
checkpointed ``AgentGraphState`` (classification, Continuity routing intent, woven
context packet, execution plan, worker record) and re-runs the deterministic capability
scoring over the same registry to name the scored candidates.

What is replayed: SED transport only (``edms_s_fixture_registry``). The fixture registry
serves *only* ``edms``; a plan that binds ``platform.search_knowledge`` therefore dies at
descriptor fetch here. That is recorded as a plan fallback, never as «the product made no
attempt» — the report keeps those apart.

Output: ``artifacts/agent_s/diag/turns.json`` — one record per case/turn/run. No answer
text is stored, only a structural class and its length (I: logs do not carry the prose).
"""

from __future__ import annotations

import argparse
import asyncio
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

from edms_s_fixture_registry import FixtureBook, FixtureMcpRegistry  # noqa: E402
from scenario_observe import HopLogCapture, run_turn  # noqa: E402
from scenario_ports import CallLedger  # noqa: E402
from scenario_stack import build_scenario_stack, configure_logging, load_env_file  # noqa: E402

from palatium_ai.application.services import mcp_capabilities as capability_module  # noqa: E402
from palatium_ai.domain.mcp.agent_s_eval import DEV_CASES, TEST_CASES, select_cases  # noqa: E402
from palatium_ai.domain.mcp.discovery_policy import McpDiscoveryPolicy  # noqa: E402

if TYPE_CHECKING:
    from collections.abc import Sequence

    from palatium_ai.core.config.settings import Settings

DEFAULT_USER = "Vabishchevich_H"
DEV_IDS = frozenset(case.case_id for case in DEV_CASES)
TEST_IDS = frozenset(case.case_id for case in TEST_CASES)
CASE_TIMEOUT_SECONDS = 240.0

_REFUSAL_MARKERS = (
    "не удалось",
    "не найдено",
    "нет данных",
    "не могу",
    "недоступ",
    "не удаётся",
    "источник",
    "приложите",
    "уточните",
)
_ECHO_JACCARD = 0.6


class SoftHopLogCapture(HopLogCapture):
    def require_json_logs(self) -> None:
        return


class JsonEventCollector(logging.Handler):
    """Collects the rendered JSON ops events the diagnosis reads (traces, gate lines)."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.by_task: dict[str, dict[str, list[dict[str, Any]]]] = {}

    def emit(self, record: logging.LogRecord) -> None:
        payload = _payload(record)
        if payload is None:
            return
        task_id = str(payload.get("task_id") or payload.get("turn_id") or "").strip()
        event = str(payload.get("event") or "").strip()
        if not task_id or not event:
            return
        self.by_task.setdefault(task_id, {}).setdefault(event, []).append(payload)

    def for_task(self, task_id: str) -> dict[str, list[dict[str, Any]]]:
        return self.by_task.get(task_id, {})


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


def _prepare_settings(env_file: Path) -> Settings:
    os.environ["LOG_JSON"] = "1"
    os.environ["RESPONSE_CACHE_ENABLED"] = "false"
    os.environ.setdefault("MCP_SERVERS", "")
    os.environ["ORCHESTRATION_BOUNDED_TOOL_SELECTION"] = "false"
    loaded = load_env_file(env_file)
    print(
        f"env: {env_file.name} supplied {len(loaded)} missing key(s); LOG_JSON=1, bounded=false",
        file=sys.stderr,
    )
    from palatium_ai.core.config.settings import Settings

    settings = Settings()
    configure_logging(settings)
    return settings


def _v(obj: object, name: str, default: Any = None) -> Any:
    """Read from a checkpointed value that may be a dict or a revived pydantic model."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _words(text: str) -> set[str]:
    import re

    raw = re.findall(r"[^\W_]{3,}", text, flags=re.UNICODE)
    return {token.lower() for token in raw}


def _answer_class(
    text: str,
    *,
    user_text: str,
    requires_clarification: bool,
    refusal_reason: str,
    execution_status: str,
    execution_error: str,
) -> str:
    """Structural class of the assistant answer; no prose is stored."""
    lowered = text.strip().lower()
    if requires_clarification:
        return "clarify"
    if execution_status == "failure":
        error = execution_error.lower()
        if "mcp capability unavailable" in error or "mcp server unavailable" in error:
            return "capability_refusal"
    if any(marker in lowered for marker in _REFUSAL_MARKERS):
        return "template_refusal"
    ask_words = _words(user_text)
    answer_words = _words(text)
    if ask_words and answer_words:
        overlap = len(ask_words & answer_words) / len(ask_words)
        if overlap >= _ECHO_JACCARD and len(answer_words) <= len(ask_words) * 3:
            return "echo_goal"
    if refusal_reason:
        return "honest_refusal"
    return "prose_without_tool"


def _answer_text(observation: object) -> str:
    return str(getattr(observation, "answer_text", "") or "")


def _tokens(observation: object) -> int:
    from scenario_observe import HopSample

    hops = getattr(observation, "hops", None)
    if isinstance(hops, HopSample):
        return hops.token_total
    return 0


def _call_tools(calls: Sequence[object]) -> list[str]:
    return [str(getattr(call, "tool", "")) for call in calls]


async def _index_probe(index: object, packet: object) -> dict[str, Any]:
    """Re-measure the deterministic resolver over the same registry and inputs."""
    task_text = str(_v(packet, "user_text", "") or "")
    requested = tuple(_v(packet, "candidate_capabilities", ()) or ())
    answer_source = str(_v(packet, "answer_source", "none") or "none")
    binding = await index.resolve_best(  # type: ignore[attr-defined]
        task_text=task_text,
        requested_capabilities=requested,
        answer_source=answer_source,
    )
    discovered = await index.discover()  # type: ignore[attr-defined]
    pool = discovered
    if answer_source == "knowledge_corpus":
        pool = [item for item in discovered if item.server_name != "edms"]
    scored = capability_module._score_bindings(
        pool,
        task_text=task_text,
        requested_capabilities=requested,
        local_retrieval_empty=False,
    )
    edms_default = None
    if answer_source == "edms_corpus":
        pick = capability_module._pick_edms_for_answer_source(task_text, discovered)
        edms_default = f"{pick.server_name}.{pick.tool_name}" if pick is not None else None
    return {
        "binding": f"{binding.server_name}.{binding.tool_name}" if binding is not None else None,
        "edms_world_default": edms_default,
        "top_scored": [
            {
                "server": item.server_name,
                "tool": item.tool_name,
                "capability": item.capability,
                "score": score,
            }
            for score, item in scored[:5]
        ],
        "discovered_tools": len({item.tool_name for item in discovered}),
    }


def _turn_facts(
    *,
    state: dict[str, Any],
    observation: object,
    calls: Sequence[object],
    user_text: str,
    events: dict[str, list[dict[str, Any]]],
    index_probe: dict[str, Any] | None,
) -> dict[str, Any]:
    classification = state.get("classification")
    intent = _v(classification, "output")
    routing = state.get("routing_intent")
    bundle = state.get("context_bundle")
    weaver = _v(bundle, "output")
    packet = _v(weaver, "context_packet")
    plan = _v(packet, "execution_plan")
    execution = state.get("execution")
    worker = _v(execution, "worker_result")
    findings = _v(worker, "findings", ()) or ()

    intent_facts = {
        "task_kind": str(_v(intent, "task_kind", "") or ""),
        "requires_mcp": bool(_v(intent, "requires_mcp", False)),
        "requires_user_choice": bool(_v(intent, "requires_user_choice", False)),
        "underspecification_kind": str(_v(intent, "underspecification_kind", "") or ""),
        "grounding": str(_v(intent, "grounding", "") or ""),
        "candidate_capabilities": list(_v(intent, "candidate_capabilities", ()) or ()),
        "attachment_focus": str(_v(intent, "attachment_focus", "") or ""),
        "attachment_scope": str(_v(intent, "attachment_scope", "") or ""),
        "file_reference": str(_v(intent, "file_reference", "") or ""),
    }
    routing_facts = {
        "task_kind": str(_v(routing, "task_kind", "") or ""),
        "requires_mcp": bool(_v(routing, "requires_mcp", False)),
        "answer_source": str(_v(routing, "answer_source", "") or ""),
        "grounding": str(_v(routing, "grounding", "") or ""),
        "grounding_reason": str(_v(routing, "grounding_reason", "") or "")[:160],
        "continuation_kind": str(_v(routing, "continuation_kind", "") or ""),
        "candidate_capabilities": list(_v(routing, "candidate_capabilities", ()) or ()),
        "reasoning": str(_v(routing, "reasoning", "") or "")[:300],
    }
    packet_facts = {
        "task_kind": str(_v(packet, "task_kind", "") or ""),
        "route": str(_v(packet, "route", "") or ""),
        "requires_mcp": bool(_v(packet, "requires_mcp", False)),
        "answer_source": str(_v(packet, "answer_source", "") or ""),
        "grounding": str(_v(packet, "grounding", "") or ""),
        "local_retrieval_empty": bool(_v(packet, "local_retrieval_empty", False)),
    }
    plan_facts = {
        "strategy": str(_v(plan, "strategy", "") or ""),
        "requires_tool_call": bool(_v(plan, "requires_tool_call", False)),
        "server_name": _v(plan, "server_name"),
        "tool_name": _v(plan, "tool_name"),
        "rationale": str(_v(plan, "rationale", "") or "")[:200],
    }
    gate = None
    if plan is not None:
        decision = McpDiscoveryPolicy.should_attempt_tool_execution(
            requires_mcp=bool(_v(packet, "requires_mcp", False)),
            requires_tool_call=bool(_v(plan, "requires_tool_call", False)),
            selected_strategy=str(_v(plan, "strategy", "") or ""),  # type: ignore[arg-type]
        )
        gate = {"allowed": decision.allowed, "reason": decision.reason}

    call_tools = _call_tools(calls)
    execution_status = str(_v(execution, "status", "") or "")
    execution_error = str(_v(execution, "error", "") or "")
    requires_clarification = bool(state.get("requires_clarification", False))
    refusal_reason = str(state.get("refusal_reason", "") or "")
    text = _answer_text(observation)

    node = _first_failing_node(
        calls=call_tools,
        packet=packet_facts,
        plan=plan_facts,
        gate=gate,
        execution_status=execution_status,
        execution_error=execution_error,
    )
    trace = (events.get("agent.turn.trace") or [{}])[-1]
    return {
        "user_text_chars": len(user_text),
        "calls": call_tools,
        "intent": intent_facts,
        "intent_confidence": float(_v(classification, "confidence", 0.0) or 0.0),
        "routing": routing_facts,
        "packet": packet_facts,
        "answer_source_propagation_gap": bool(
            routing_facts["answer_source"] and packet_facts["answer_source"] != routing_facts["answer_source"]
        ),
        "plan": plan_facts,
        "gate": gate,
        "index": index_probe,
        "execution": {
            "status": execution_status,
            "error": execution_error,
            "findings": len(findings),
        },
        "requires_clarification": requires_clarification,
        "clarification_reason": str(state.get("clarification_reason", "") or ""),
        "refusal_reason": refusal_reason,
        "answer_class": _answer_class(
            text,
            user_text=user_text,
            requires_clarification=requires_clarification,
            refusal_reason=refusal_reason,
            execution_status=execution_status,
            execution_error=execution_error,
        ),
        "answer_chars": len(text),
        "node": node,
        "stop_reason": trace.get("stop_reason"),
        "tool_selection_stop": trace.get("tool_selection_stop"),
    }


def _first_failing_node(
    *,
    calls: Sequence[str],
    packet: dict[str, Any],
    plan: dict[str, Any],
    gate: dict[str, Any] | None,
    execution_status: str,
    execution_error: str,
) -> str:
    if calls:
        return "tool_called"
    if not packet:
        return "state_missing"
    route = packet.get("route")
    if route in {"formatter", "clarification"}:
        return f"ExecutionPlanner._route_local_plan (route={route})"
    if not plan.get("requires_tool_call"):
        if gate is not None and not gate.get("allowed"):
            return f"McpDiscoveryPolicy.should_attempt_tool_execution ({gate.get('reason')})"
        return "plan.requires_tool_call=false (no MCP attempt by design)"
    server = str(plan.get("server_name") or "")
    tool = str(plan.get("tool_name") or "")
    if server == "platform" and tool == "search_knowledge":
        if execution_status == "failure" and "mcp capability unavailable" in execution_error.lower():
            return "Researcher.fetch_mcp_descriptor (platform.search_knowledge not served here)"
        return "ExecutionPlanner._try_discovered_mcp (no EDMS binding → platform.search_knowledge)"
    return f"Researcher MCP execution ({server}.{tool})"


async def _read_state(stack: Any, *, thread_id: str, task_id: str) -> dict[str, Any]:
    from scenario_observe import read_state

    try:
        return await read_state(stack.graph, thread_id=thread_id, task_id=task_id)
    except Exception as exc:  # noqa: BLE001 — a missing checkpoint is a data point
        print(f"  state read failed: {exc}", file=sys.stderr)
        return {}


def _render(records: Sequence[dict[str, Any]]) -> str:
    lines = [
        "| кейс | прогонов | вызовов | node | класс ответа | answer_source | plan | gate |",
        "|---|---|---|---|---|---|---|---|",
    ]
    lines.extend(
        "| {case} | {runs} | {calls} | {node} | {klass} | {source} | {plan} | {gate} |".format(
            case=record["case_id"],
            runs=record["runs"],
            calls=record["calls"],
            node=record["node"],
            klass=record["answer_class"],
            source=record["answer_source"],
            plan=record["plan"],
            gate=record["gate"],
        )
        for record in records
    )
    return "\n".join(lines)


def _summarise(records: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        grouped.setdefault(record["case_id"], []).append(record)
    out: list[dict[str, Any]] = []
    for case_id in sorted(grouped, key=lambda key: int(key[1:])):
        rows = grouped[case_id]
        out.append(
            {
                "case_id": case_id,
                "turns": len(rows),
                "runs": len({row["run"] for row in rows}),
                "calls": sum(len(row["calls"]) for row in rows),
                "zero_call_runs": len(
                    [run for run in {row["run"] for row in rows} if not any(row["calls"] for row in rows if row["run"] == run)]
                ),
                "node": _mode([row["node"] for row in rows]),
                "answer_class": _mode([row["answer_class"] for row in rows]),
                "answer_source": _mode([row["packet"]["answer_source"] for row in rows]),
                "routing_answer_source": _mode([row["routing"]["answer_source"] for row in rows]),
                "propagation_gaps": sum(1 for row in rows if row["answer_source_propagation_gap"]),
                "plan": _mode(
                    [f"{row['plan']['strategy']}|{row['plan']['server_name']}.{row['plan']['tool_name']}" for row in rows]
                ),
                "gate": _mode([str(row["gate"]) for row in rows]),
                "intent_task_kind": _mode([row["intent"]["task_kind"] for row in rows]),
                "routing_task_kind": _mode([row["routing"]["task_kind"] for row in rows]),
                "requires_mcp_intent": _mode([str(row["intent"]["requires_mcp"]) for row in rows]),
                "requires_mcp_packet": _mode([str(row["packet"]["requires_mcp"]) for row in rows]),
                "index_binding": _mode([str((row["index"] or {}).get("binding")) for row in rows]),
                "index_top": [item for row in rows[:1] for item in (row["index"] or {}).get("top_scored", [])],
            }
        )
    return out


def _mode(values: Sequence[str]) -> str:
    from collections import Counter

    if not values:
        return ""
    counts = Counter(values)
    top = counts.most_common()
    best, count = top[0]
    return f"{best} ({count}/{len(values)})"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--cases", nargs="*", default=None)
    parser.add_argument("--include-test", action="store_true")
    parser.add_argument("--env-file", type=Path, default=Path("env/.env"))
    parser.add_argument("--out", type=Path, default=Path("artifacts/agent_s/diag"))
    parser.add_argument(
        "--org-id",
        default="",
        help="Non-empty org id simulates a live SED session (Continuity has_sed_session).",
    )
    parser.add_argument(
        "--resummarise",
        action="store_true",
        help="No LLM: re-aggregate an existing turns file under --out and rewrite its summary.",
    )
    args = parser.parse_args(argv)

    if args.resummarise:
        path = args.out / ("turns.json" if not args.org_id else "turns_sed.json")
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["summary"] = _summarise(payload["records"])
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(_render(payload["summary"]))
        print(f"resummarised {path}", file=sys.stderr)
        return 0

    cases = list(select_cases(args.cases, include_test=args.include_test))
    if not args.include_test:
        cases = [case for case in cases if case.case_id in DEV_IDS]
    settings = _prepare_settings(args.env_file.resolve())
    ledger = CallLedger()
    book = FixtureBook.load()
    registry = FixtureMcpRegistry(book=book)
    started = time.perf_counter()
    records: list[dict[str, Any]] = []

    async def run() -> None:
        stack = await build_scenario_stack(
            settings,
            ledger=ledger,
            user_id=DEFAULT_USER,
            org_id=(args.org_id or None),
            mcp_registry=registry,
        )
        capture = SoftHopLogCapture()
        collector = JsonEventCollector()
        root = logging.getLogger()
        root.addHandler(capture)
        root.addHandler(collector)
        try:
            from palatium_ai.application.services.mcp_capabilities import MCPCapabilityIndex

            index = MCPCapabilityIndex(registry)
            for case in cases:
                for run_index in range(1, args.runs + 1):
                    registry.bind_case(case)
                    thread_id = f"agent-s-{case.case_id}-r{run_index}"
                    print(f"→ {case.case_id} run {run_index}/{args.runs}", file=sys.stderr)
                    for turn_index, text in enumerate(case.turns, start=1):
                        task_id = f"{thread_id}-t{turn_index}"
                        before = len(registry.calls)
                        observation = await asyncio.wait_for(
                            run_turn(
                                stack.service,
                                text=text,
                                thread_id=thread_id,
                                task_id=task_id,
                                user_id=stack.user_id,
                                org_id=stack.org_id,
                                capture=capture,
                                scenario_id=case.case_id,
                                turn_index=turn_index,
                            ),
                            timeout=CASE_TIMEOUT_SECONDS,
                        )
                        state = await _read_state(stack, thread_id=thread_id, task_id=task_id)
                        packet = _v(_v(state.get("context_bundle"), "output"), "context_packet")
                        probe = await _index_probe(index, packet) if packet is not None else None
                        facts = _turn_facts(
                            state=state,
                            observation=observation,
                            calls=registry.calls[before:],
                            user_text=text,
                            events=collector.for_task(task_id),
                            index_probe=probe,
                        )
                        records.append(
                            {
                                "case_id": case.case_id,
                                "run": run_index,
                                "turn": turn_index,
                                "tokens": _tokens(observation),
                                **facts,
                            }
                        )
                        print(
                            f"   t{turn_index} calls={facts['calls']} node={facts['node']} "
                            f"class={facts['answer_class']} src={facts['packet']['answer_source']}"
                            f" plan={facts['plan']['strategy']}",
                            file=sys.stderr,
                        )
        finally:
            root.removeHandler(capture)
            root.removeHandler(collector)

    asyncio.run(run())
    elapsed = round(time.perf_counter() - started, 1)
    summary = _summarise(records)
    payload = {
        "org_id": args.org_id or None,
        "runs": args.runs,
        "elapsed_s": elapsed,
        "turns": len(records),
        "summary": summary,
        "records": records,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / ("turns.json" if not args.org_id else "turns_sed.json")
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(_render(summary))
    print(f"wrote {path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
