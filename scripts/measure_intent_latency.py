r"""Intent-retry calibration: p95 of the classifier and of the writer hop (D10).

``policy.yaml`` ships ``intent_retry`` empty on purpose: its two numbers are the p95 of the
classifier and the p95 of the writer, and a threshold taken under the wrong conditions is a
threshold *of those conditions*. After the D10-ка diagnosis the wrong conditions have a name:
the gateway caches chat answers for an hour (``GET /cache/ping`` → ``redis``, ``ttl=3600``), so
latency measured through it describes the cache, not the model. Any previous table taken that
way — including the ones D10 was supposed to be calibrated from — is retracted.

So this instrument:

* refuses a capture whose ``provenance.json`` does not show a cache bypass (``D10-ка``);
* reads ``agent.turn.hops``, the one event that carries the per-node ``hop_ms`` map, and not
  the derived ``turn_rows`` — those keep only ``hop_slowest_*``, i.e. one node per turn, and a
  per-node p95 cannot be recovered from it (reading it would answer "no samples" for a log
  full of samples, the defect class the completion-budget tool was fixed for);
* evaluates the retry projection with the shipped ``IntentRetryPolicy.decide`` — the same
  arithmetic the node runs — so the table cannot drift away from the gate.

Usage::

    # the canonical set: cache-bypassed series under docs/hardening/results/metrics
    uv run python scripts/measure_intent_latency.py --series artifacts/scenarios/nc-t00-turn2 ...

    # a raw capture plus the provenance written next to it
    uv run python scripts/measure_intent_latency.py --log ops/live.jsonl --provenance ops/provenance.json

    # machine-readable, for docs/slo.md
    uv run python scripts/measure_intent_latency.py --series ... --json

Nothing is written back: filling ``intent_retry`` stays a reviewed edit of ``policy.yaml``.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import sys

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any, cast

from palatium_ai.application.orchestration import policy
from palatium_ai.application.services.intent_retry_gate import narrowest_bound_latency_ms
from palatium_ai.domain.policies.intent_retry import IntentRetryCalibration, IntentRetryGate, IntentRetryPolicy
from palatium_ai.domain.sla.gates import percentile

#: Event carrying ``hop_ms`` (``core/observability/hop_timings.py``); one per finished turn.
HOP_EVENT = "agent.turn.hops"
#: Event naming the model the route actually sent; the calibration is bound to that id.
LLM_CALL_EVENT = "harness.llm_call"
#: The Intent hop (small tier) — the first number of the block.
CLASSIFIER_NODE = "intent_classifier"
#: The writer of the narrow rows (``policy.yaml``: ``writer: formatter``) — the second number.
WRITER_NODE = "formatter"
#: Below this many samples a node's p95 is noise, not a measurement (same convention as
#: ``scripts/measure_completion_budget.py``): it is printed, never projected.
DEFAULT_MIN_SAMPLES = 30
#: The projection answers "does the retry fit", not "is the block fresh"; freshness is a
#: separate axis (T-R1d), so the value is never read by ``IntentRetryPolicy.decide``.
_UNUSED_MAX_AGE_DAYS = 0


@dataclass
class NodeSamples:
    """Per-node durations plus the model ids the run really sent."""

    by_node: dict[str, list[float]] = field(default_factory=dict)
    models: dict[str, int] = field(default_factory=dict)
    turns: int = 0
    #: Turns whose hops record carried no ``hop_ms`` map — counted, never treated as zero.
    without_map: int = 0
    #: ``--warmup`` turns the runner discarded on purpose: excluded from every percentile.
    warmup: int = 0

    def add(self, record: Mapping[str, Any]) -> None:
        by_node = record.get("hop_ms")
        if not isinstance(by_node, Mapping):
            self.without_map += 1
            return
        self.turns += 1
        for node, value in by_node.items():
            ms = _as_float(value)
            if ms is None:
                continue
            self.by_node.setdefault(str(node), []).append(ms)

    def add_model(self, record: Mapping[str, Any]) -> None:
        model = record.get("model")
        if isinstance(model, str) and model.strip():
            self.models[model.strip()] = self.models.get(model.strip(), 0) + 1

    def node(self, name: str) -> list[float]:
        return self.by_node.get(name, [])


def collect(records: Iterable[Mapping[str, Any]]) -> NodeSamples:
    """Group ``agent.turn.hops`` records by node; every other event is ignored.

    A ``--warmup`` turn is excluded: the runner runs it *discarded* precisely so the cold
    start does not reach the measured series («one discarded turn per scenario first»), and
    it is a different utterance anyway (a bare greeting, not the scenario's turn). Counting
    it put a cold start into the tail: the 2026-11-26 social series reported
    ``intent_classifier`` max = 8434 ms that way.
    """
    samples = NodeSamples()
    for record in records:
        event = _event(record)
        if event == HOP_EVENT:
            if _is_warmup(record):
                samples.warmup += 1
                continue
            samples.add(record)
        elif event == LLM_CALL_EVENT:
            if _is_warmup(record):
                samples.warmup += 1
                continue
            samples.add_model(record)
    return samples


def _is_warmup(record: Mapping[str, Any]) -> bool:
    """The runner marks a discarded turn ``...-warmup`` in every id it writes."""
    ids = ("thread_id", "task_id", "run_id")
    return any(isinstance(record.get(key), str) and "warmup" in str(record[key]).lower() for key in ids)


def iter_records(log_paths: Iterable[Path]) -> Iterator[Mapping[str, Any]]:
    """Parsed log events, by the shared parser (console renderer *and* JSONL).

    The parser is reused from ``scripts/measure_completion_budget.py`` rather than loaded a
    second time: two instruments reading the same physical line differently is how a log full
    of samples reports ``n=0``.
    """
    budget_tool = _sibling_module("measure_completion_budget")
    lines: list[str] = []
    for path in log_paths:
        lines.extend(path.read_text(encoding="utf-8").splitlines())
    yield from cast("Iterable[Mapping[str, Any]]", budget_tool.iter_records(lines))


def read_provenance(path: Path) -> dict[str, Any]:
    """Load a run's provenance; raise when it cannot prove the cache was bypassed."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{path}: provenance is not a JSON object")
    if not _proves_cache_bypass(payload):
        raise ValueError(
            f"{path}: no cache bypass in provenance — latency measured through the gateway cache "
            f"describes the cache, not the model (D10-ка)"
        )
    return cast("dict[str, Any]", payload)


def measured_at(provenances: Iterable[Mapping[str, Any]]) -> str:
    """Latest ``run_window.finished_at_utc`` date across the inputs (``""`` when unknown)."""
    dates: list[str] = []
    for payload in provenances:
        window = payload.get("run_window")
        if not isinstance(window, Mapping):
            continue
        finished = window.get("finished_at_utc")
        if isinstance(finished, str) and len(finished) >= 10:
            dates.append(finished[:10])
    return max(dates) if dates else ""


def node_rows(samples: NodeSamples, *, min_samples: int) -> list[dict[str, Any]]:
    """The table: one row per node, with the sample count the p95 rests on."""
    rows: list[dict[str, Any]] = []
    for name in sorted(samples.by_node, key=lambda node: -len(samples.by_node[node])):
        values = samples.by_node[name]
        rows.append(
            {
                "node": name,
                "samples": len(values),
                "p50_ms": round(percentile(values, pct=50.0), 1),
                "p95_ms": round(percentile(values, pct=95.0), 1),
                "max_ms": round(max(values), 1),
                "measured": len(values) >= min_samples,
            }
        )
    return rows


def projection(
    samples: NodeSamples,
    *,
    min_samples: int,
    bound_ms: int,
    measured_on: str,
    label: str,
) -> dict[str, Any]:
    """Decide the retry for one latency bound, via the shipped policy (no copied arithmetic).

    ``elapsed`` is the failed first call: its own median is the typical turn, its tail is the
    turn that was already slow when it failed. Both are shown — the gate sees the real elapsed,
    so only the pair describes the range the guard will actually meet.
    """
    classifier = samples.node(CLASSIFIER_NODE)
    writer = samples.node(WRITER_NODE)
    if len(classifier) < min_samples or len(writer) < min_samples:
        return {"label": label, "bound_ms": bound_ms, "fits": None, "why": "insufficient_samples"}
    calibration = IntentRetryCalibration(
        measured_at=measured_on or "1970-01-01",
        max_age_days=_UNUSED_MAX_AGE_DAYS,
        model=_dominant_model(samples),
        p95_classifier_ms=math.ceil(percentile(classifier, pct=95.0)),
        p95_writer_floor_ms=math.ceil(percentile(writer, pct=95.0)),
    )
    gate = IntentRetryGate(reason=None, calibration=calibration)
    projected: dict[str, Any] = {}
    for name, elapsed in (
        ("p50", math.ceil(percentile(classifier, pct=50.0))),
        ("p95", math.ceil(percentile(classifier, pct=95.0))),
    ):
        decision = IntentRetryPolicy.decide(
            failure="transient",
            gate=gate,
            already_retried=False,
            elapsed_ms=elapsed,
            narrowest_latency_ms=bound_ms,
        )
        projected[name] = {
            "elapsed_ms": elapsed,
            "projected_ms": elapsed + calibration.p95_classifier_ms + calibration.p95_writer_floor_ms,
            "outcome": decision.outcome,
        }
    return {
        "label": label,
        "bound_ms": bound_ms,
        "p95_classifier_ms": calibration.p95_classifier_ms,
        "p95_writer_floor_ms": calibration.p95_writer_floor_ms,
        "projected": projected,
        "fits": all(row["outcome"] == "retried" for row in projected.values()),
    }


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        logs, provenances = _inputs(args)
    except (OSError, ValueError) as exc:
        print(f"FAIL {exc}")
        return 2
    samples = collect(iter_records(logs))
    on = measured_at(provenances)
    nodes = node_rows(samples, min_samples=args.min_samples)
    forced = next((note for note in map(forced_judge_note, provenances) if note), "")
    if forced and not args.judged:
        print(
            "FAIL this capture forced the judged route (judged_turn marker): its confidence was "
            "rewritten on purpose, so its writer/classifier mix is not the shipped turn's — a "
            "retry calibrated here would take a composed card's p95 for a spoken reply's. Pass "
            "--judged to read the per-node numbers only (no projection)."
        )
        return 2
    runtime = projection(
        samples,
        min_samples=args.min_samples,
        bound_ms=narrowest_bound_latency_ms(),
        measured_on=on,
        label="runtime: narrowest_bound_latency_ms",
    )
    rows = [
        projection(samples, min_samples=args.min_samples, bound_ms=row.latency_budget_ms, measured_on=on, label=name)
        for name, row in policy.shipped_policy().intents.items()
        if row.writer is not None
    ]
    if forced:
        # The route was manufactured: report the nodes, refuse to project a retry from them.
        runtime = {"label": runtime["label"], "bound_ms": runtime["bound_ms"], "fits": None, "why": "forced_capture"}
        rows = []

    if args.json:
        print(
            json.dumps(
                {
                    "measured_at": on,
                    "turns": samples.turns,
                    "turns_without_hop_ms": samples.without_map,
                    "warmup_records_skipped": samples.warmup,
                    "min_samples": args.min_samples,
                    "models": samples.models,
                    "nodes": nodes,
                    "forced_capture": bool(forced),
                    "runtime_bound": runtime,
                    "rows": rows,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    _print_report(samples, nodes=nodes, runtime=runtime, rows=rows, on=on, min_samples=args.min_samples, forced=forced)
    return 0


def _print_report(
    samples: NodeSamples,
    *,
    nodes: list[dict[str, Any]],
    runtime: dict[str, Any],
    rows: list[dict[str, Any]],
    on: str,
    min_samples: int,
    forced: str = "",
) -> None:
    models = ", ".join(f"{name}×{count}" for name, count in sorted(samples.models.items())) or "not recorded"
    print(f"intent-retry calibration — measured_at={on or 'unknown'} turns={samples.turns} min_samples={min_samples}")
    print(f"models in this capture: {models}")
    if forced:
        print("forced judged capture: per-node numbers only, the retry projection is not calibrated from it")
        print("  (the route was manufactured by rewriting worker_confidence; see the judged_turn marker)")
    if samples.warmup:
        print(f"skipped {samples.warmup} warmup record(s): the runner discards that turn on purpose")
    if samples.without_map:
        print(f"skipped {samples.without_map} hops record(s) with no hop_ms map (not counted as zero)")
    print()
    header = f"{'node':<32}{'n':>6}{'p50_ms':>10}{'p95_ms':>10}{'max_ms':>10}"
    print(header)
    print("-" * len(header))
    for row in nodes:
        print(f"{row['node']:<32}{row['samples']:>6}{row['p50_ms']:>10.1f}{row['p95_ms']:>10.1f}{row['max_ms']:>10.1f}")
    thin = [str(row["node"]) for row in nodes if not row["measured"]]
    if thin:
        print()
        print(f"insufficient samples (<{min_samples}), p95 is indicative only: {', '.join(thin)}")
    print()
    _print_projection(runtime, min_samples=min_samples)
    print()
    print(f"per-row projection ({'row budget'}; the runtime bound above is what the gate uses)")
    _print_projection_table(rows)


def _print_projection(runtime: dict[str, Any], *, min_samples: int) -> None:
    print(f"runtime bound = {runtime['bound_ms']} ms ({runtime['label']})")
    if runtime.get("fits") is None:
        print(f"  no projection: {runtime.get('why')} — a p95 needs at least {min_samples} samples per node")
        return
    print(f"  p95_classifier={runtime['p95_classifier_ms']} ms  p95_writer_floor={runtime['p95_writer_floor_ms']} ms")
    projected = cast("Mapping[str, Mapping[str, Any]]", runtime["projected"])
    for name in ("p50", "p95"):
        row = projected[name]
        print(f"  elapsed={name}: {row['elapsed_ms']} → projected {row['projected_ms']} ms → {row['outcome']}")


def _print_projection_table(rows: list[dict[str, Any]]) -> None:
    header = f"{'intent':<24}{'budget_ms':>10}{'proj_p50':>10}{'proj_p95':>10}  verdict"
    print(header)
    print("-" * len(header))
    for row in rows:
        projected = row.get("projected")
        if not isinstance(projected, Mapping):
            print(f"{row['label']:<24}{row['bound_ms']:>10}{'-':>10}{'-':>10}  {row.get('why')}")
            continue
        p50 = cast("Mapping[str, Any]", projected["p50"])
        p95 = cast("Mapping[str, Any]", projected["p95"])
        verdict = "fits" if row["fits"] else f"blocked ({p50['outcome']}/{p95['outcome']})"
        print(f"{row['label']:<24}{row['bound_ms']:>10}{p50['projected_ms']:>10}{p95['projected_ms']:>10}  {verdict}")


def _inputs(args: argparse.Namespace) -> tuple[list[Path], list[dict[str, Any]]]:
    """Resolve log files and their provenances; a series dir must carry ``provenance.json``."""
    logs: list[Path] = []
    provenances: list[dict[str, Any]] = []
    for raw in args.series:
        directory = Path(raw)
        log = directory / "logs.jsonl"
        if not log.is_file():
            raise ValueError(f"{directory}: no logs.jsonl")
        logs.append(log)
        provenances.append(read_provenance(_provenance_path(directory, Path(args.provenance_root))))
    if args.log:
        if not args.provenance:
            raise ValueError("--log needs --provenance: an unproven capture cannot be calibrated from")
        logs.append(Path(args.log))
        provenances.append(read_provenance(Path(args.provenance)))
    if not logs:
        raise ValueError("no input: pass --series DIR... or --log FILE --provenance FILE")
    return logs, provenances


#: A capture that says it kept the cache must never be read as cache-free by substring luck
#: («NOT bypassed» contains «bypass», and that made a fail-open gate until 2026-11-26).
_CACHE_KEPT_MARKERS = (
    "not bypassed",
    "not bypass",
    "bypass not applied",
    "no bypass",
    "without bypass",
    "cache kept",
    "cache stood",
    "not calibrated",
    "cannot calibrate",
)


def _proves_cache_bypass(payload: Mapping[str, Any]) -> bool:
    """A capture counts as cache-free only when its provenance says so in words.

    Fail-closed twice over: a string that names the cache being kept is discarded even when
    it also contains a bypass word, and the marker has to be present at all (missing
    provenance is not a bypass).
    """
    for key in ("cache_bypass", "gateway_cache"):
        value = payload.get(key)
        if not isinstance(value, str):
            continue
        lowered = value.lower()
        if any(marker in lowered for marker in _CACHE_KEPT_MARKERS):
            continue
        if any(marker in lowered for marker in ("no-cache", "bypass")):
            return True
    return False


def forced_judge_note(payload: Mapping[str, Any]) -> str:
    """What a capture says about a *forced* route (``scenario_experiments.install_worker_confidence``).

    A forced capture is legitimate evidence for one thing — the cost of the judged call — and it
    is not evidence for the shipped turn's distribution: the entry node already carries
    ``worker_confidence`` rewritten below the Critic gate, so the writer composes where a natural
    turn would have rendered. Calibrating ``intent_retry`` from it would put a capability writer's
    p95 (1832 ms) where the narrow rows' floor (350 ms) belongs. Empty string = natural capture.
    """
    value = payload.get("judged_turn")
    return value.strip() if isinstance(value, str) else ""


def _provenance_path(directory: Path, published_root: Path) -> Path:
    """The run's own provenance: next to the logs, else the published copy under ``--provenance-root``."""
    candidates = [directory / "provenance.json", directory / "run_meta.json", published_root / directory.name / "provenance.json"]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    tried = ", ".join(str(candidate) for candidate in candidates)
    raise ValueError(f"{directory}: no provenance (tried {tried}) — the capture cannot be calibrated from")


def _dominant_model(samples: NodeSamples) -> str:
    if not samples.models:
        return ""
    return max(samples.models.items(), key=lambda item: item[1])[0]


def _event(record: Mapping[str, Any]) -> str:
    for key in ("event", "event_name", "message"):
        value = record.get(key)
        if isinstance(value, str):
            return value
    return ""


def _as_float(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    return None


def _sibling_module(name: str) -> ModuleType:
    """Load a sibling script by path: ``scripts/`` is not an importable package."""
    path = Path(__file__).resolve().parent / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"palatium_scripts_{name}", path)
    if spec is None or spec.loader is None:  # pragma: no cover - a missing script is a broken checkout
        raise RuntimeError(f"sibling script not found: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="p95 classifier/writer hops for policy.intent_retry (D10).")
    parser.add_argument("--series", nargs="*", default=[], help="run directories with logs.jsonl + provenance.json")
    parser.add_argument("--log", default="", help="raw capture (console or JSONL); needs --provenance")
    parser.add_argument("--provenance", default="", help="provenance.json for --log")
    parser.add_argument(
        "--provenance-root",
        default="docs/hardening/results/metrics",
        help="where published provenance.json copies live (used when a --series dir has none)",
    )
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument(
        "--judged",
        action="store_true",
        help="read a forced judged capture (judged_turn marker): per-node numbers only, no retry projection",
    )
    parser.add_argument("--min-samples", type=int, default=DEFAULT_MIN_SAMPLES)
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
