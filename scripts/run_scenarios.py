# scripts/run_scenarios.py

"""End-to-end scenario runner: real graph, real gateway, deterministic checks.

Usage (Windows PowerShell):

    # 1. schema/loader only — no network, no env file, safe in CI
    uv run python scripts/run_scenarios.py --check

    # 2. run the social scenarios against the local gateway
    uv run python scripts/run_scenarios.py --live --category social --env-file env/.env

    # 3. one probe turn
    uv run python scripts/run_scenarios.py --live --probe "привет" --env-file env/.env

Safety, in the order it is enforced:

1. ``--live`` is required for anything that touches a model; ``--check`` never does.
2. The gateway must be *local* (loopback / compose service name). A scenario run must not
   quietly send a synthetic conversation to a public endpoint.
3. ``RESPONSE_CACHE_ENABLED`` is pinned to ``false`` before ``Settings()`` and asserted
   afterwards: a cached turn replays a stored answer and would fake both TTFT and cost.
4. ``LOG_JSON`` is pinned to ``1``: the hop parser reads ``agent.turn.hops`` as JSON.
5. Secrets are never printed: only scheme/host and counts leave this process.

Nothing is committed: ``dialogue.md`` and ``artifacts/scenarios/`` are gitignored.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast
from urllib.parse import urlparse

from scenario_checks import check_closing_diversity, check_turn
from scenario_observe import (
    HopLogCapture,
    TurnObservation,
    load_fixture_baseline,
    read_state,
    read_turn_state,
    run_turn,
)
from scenario_ports import CallLedger, FaultKind, FaultRule
from scenario_report import (
    ScenarioRun,
    render_baseline_table,
    render_console,
    render_summary,
    write_run_artifacts,
)
from scenario_schema import (
    ExpectedTurn,
    Scenario,
    ScenarioFile,
    ScenarioTurn,
    format_problems,
    load_scenario_dir,
)
from scenario_stack import ScenarioStack, build_scenario_stack, configure_logging, load_env_file

from palatium_ai.core.config.settings import Settings

if TYPE_CHECKING:
    from collections.abc import Sequence

    from scenario_observe import FixtureBaseline

__all__ = ["main"]

_REPO_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_SCENARIOS = _REPO_ROOT / "scenarios"
_DEFAULT_ARTIFACTS = _REPO_ROOT / "artifacts" / "scenarios"
_DEFAULT_ENV_FILE = _REPO_ROOT / "env" / ".env"
_DEFAULT_BASELINE = _REPO_ROOT / "tests" / "golden" / "fixtures" / "turn_hops_2026-11-18.json"

#: Hosts the runner may talk to directly: the gateway, and only the gateway.
_LOCAL_GATEWAY_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "litellm", "host.docker.internal"})
_FAULT_KINDS: frozenset[str] = frozenset({"timeout", "http_500", "invalid_json", "canned"})

#: Text of the discarded ``--warmup`` turn. A bare greeting is the cheapest real request:
#: it exercises the same two agents (classifier + writer) as the first measured turn.
_WARMUP_TEXT = "привет"

_EXIT_OK = 0
_EXIT_SCENARIO_FAILED = 1
_EXIT_USAGE = 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_scenarios",
        description="Run end-to-end scenarios against the real graph (deterministic checks).",
    )
    parser.add_argument("--check", action="store_true", help="validate scenario files and exit")
    parser.add_argument("--live", action="store_true", help="actually call the gateway (required to run)")
    parser.add_argument("--scenarios-dir", type=Path, default=_DEFAULT_SCENARIOS)
    parser.add_argument("--category", action="append", default=[], help="only these categories (repeatable)")
    parser.add_argument("--id", dest="scenario_id", default="", help="only this scenario id")
    parser.add_argument("--probe", default="", help="run one ad-hoc turn with this text instead of scenarios")
    parser.add_argument("--env-file", type=Path, default=_DEFAULT_ENV_FILE)
    parser.add_argument("--out-dir", type=Path, default=None, help="artifacts directory (default: timestamped)")
    parser.add_argument("--baseline", type=Path, default=_DEFAULT_BASELINE)
    parser.add_argument(
        "--warmup",
        action="store_true",
        help="run one discarded turn per scenario first, so the measured turns skip the cold start",
    )
    parser.add_argument(
        "--repeat",
        type=int,
        default=1,
        metavar="N",
        help="run every selected scenario N times with separate threads (a sample, not one shot)",
    )
    parser.add_argument(
        "--experiment",
        action="append",
        default=[],
        metavar="NAME",
        help=(
            "runner-only substitution (needs PALATIUM_SCENARIO_EXPERIMENTS=1): "
            "prior-said (retired no-op), ablate-social-rule, cache-bypass, "
            "formatter-tier=small|mid (writer tier measure, ADR 0028), "
            "formatter-temperature=0.4 (social only), "
            "judged-turn=0.6 (capability only — forces the Critic gate, D10 judge measurement)"
        ),
    )
    parser.add_argument(
        "--inject",
        action="append",
        default=[],
        metavar="ROLE:KIND[:N]",
        help="runner-only fault injection, e.g. intent_classifier:timeout (needs PALATIUM_SCENARIO_FAULTS=1)",
    )
    return parser


def _parse_faults(raw: Sequence[str]) -> tuple[FaultRule, ...]:
    rules: list[FaultRule] = []
    for item in raw:
        role, _, rest = item.partition(":")
        kind, _, times = rest.partition(":")
        if not role or not kind:
            msg = f"--inject expects ROLE:KIND[:N], got {item!r}"
            raise SystemExit(msg)
        if kind not in _FAULT_KINDS:
            msg = f"unknown fault kind {kind!r}; expected one of {sorted(_FAULT_KINDS)}"
            raise SystemExit(msg)
        rules.append(FaultRule(role=role, kind=cast("FaultKind", kind), times=int(times) if times else 1))
    return tuple(rules)


def _classify_host(host: str) -> str:
    """``local`` when the runner is allowed to talk to this host directly."""
    lowered = host.strip().lower()
    if not lowered:
        return "unverified"
    if lowered in _LOCAL_GATEWAY_HOSTS:
        return "local"
    if lowered.startswith(("127.", "10.", "192.168.")):
        return "local"
    return "unverified"


def _assert_local_gateway(settings: Settings) -> None:
    """Refuse to run when this process itself would call a non-local endpoint."""
    url = str(getattr(settings.llm.gateway, "base_url", "") or "")
    parsed = urlparse(url)
    host = parsed.hostname or ""
    verdict = _classify_host(host)
    print(f"gateway: scheme={parsed.scheme or '—'} host={host or '—'} → {verdict}")
    if verdict != "local":
        msg = (
            f"refusing to run: LLM gateway host {host!r} is not local. "
            "A scenario run must not send synthetic dialogue to a public endpoint."
        )
        raise SystemExit(msg)
    print(
        "tier upstreams (tier-small/tier-mid) are resolved inside the gateway container; "
        "this process never contacts them directly.",
    )


def _redirect_logs_to_file(directory: Path) -> Path:
    """Send the product JSON log to ``<artifacts>/logs.jsonl`` and free stdout for the report.

    The hop parser attaches to the logging chain itself, so moving the *console* handler
    changes only where a human reads lines. Without this, every turn's debug JSON
    interleaves with the dialogue and the metrics table becomes unreadable.
    """
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "logs.jsonl"
    root = logging.getLogger()
    for handler in root.handlers[:]:
        if isinstance(handler, logging.StreamHandler) and not isinstance(handler, logging.FileHandler):
            root.removeHandler(handler)
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(message)s"))
    handler.setLevel(root.level)
    root.addHandler(handler)
    return path


def _write_run_meta(
    out_dir: Path,
    *,
    settings: Settings,
    cache_bypass: str,
    judged_turn: str,
    experiments: Sequence[str],
    categories: set[str],
    repeat: int,
    warmup: bool,
    started_at: datetime,
) -> Path:
    """Record what this capture *is* — cache state, gateway host, window — never text.

    ``measure_intent_latency`` refuses a series whose own evidence does not say the gateway
    cache was bypassed (D10-ка). Writing it here means the artifact carries its provenance
    instead of relying on a hand-authored file placed next to it later. An empty
    ``cache_bypass`` is recorded explicitly: a capture that kept the cache cannot be
    mistaken for a cache-free one.
    """
    parsed = urlparse(str(getattr(settings.llm.gateway, "base_url", "") or ""))
    finished_at = datetime.now(UTC)
    payload: dict[str, object] = {
        "label": out_dir.name,
        "artifact_source": str(out_dir),
        "cache_bypass": cache_bypass,
        "gateway_cache": (
            "bypassed per request; RESPONSE_CACHE_ENABLED=false in the runner"
            if cache_bypass
            else "NOT bypassed: this capture cannot calibrate a latency series"
        ),
        "gateway": {"scheme": parsed.scheme, "host": parsed.hostname or ""},
        "experiments": list(experiments),
        # Empty means the Critic was never forced: the capture observed the natural route.
        "judged_turn": judged_turn,
        "categories": sorted(categories),
        "repeat": repeat,
        "warmup": warmup,
        "run_window": {
            "started_at_utc": started_at.isoformat(),
            "finished_at_utc": finished_at.isoformat(),
            "duration_seconds": round((finished_at - started_at).total_seconds(), 1),
        },
        "note": "Written by run_scenarios.py: whitelisted fields only, no prompt or answer text.",
    }
    path = out_dir / "run_meta.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _prepare_settings(env_file: Path) -> Settings:
    """Env file → process env → Settings, with the two run-mode pins forced."""
    # Pinned before Settings() so a value in the env file cannot re-enable either of them.
    os.environ["LOG_JSON"] = "1"
    os.environ["RESPONSE_CACHE_ENABLED"] = "false"
    loaded = load_env_file(env_file)
    print(f"env: {env_file.name} supplied {len(loaded)} missing key(s); LOG_JSON=1, RESPONSE_CACHE_ENABLED=false")
    settings = Settings()
    if settings.observability.response_cache_enabled:
        msg = "response cache is enabled in settings: a cached turn would fake TTFT and cost"
        raise SystemExit(msg)
    configure_logging(settings)
    return settings


async def _run_scenario(
    *,
    file: ScenarioFile,
    settings: Settings,
    capture: HopLogCapture,
    faults: tuple[FaultRule, ...],
    run_stamp: str,
    warmup: bool = False,
) -> ScenarioRun:
    scenario = file.scenario
    ledger = CallLedger()
    user_id = f"scenario-user-{scenario.id}"
    thread_id = f"scenario-{scenario.id}-{run_stamp}"
    stack = await build_scenario_stack(
        settings,
        ledger=ledger,
        user_id=user_id,
        org_id="scenario-org",
        profile=dict(scenario.profile),
        faults=faults,
        allow_faults=bool(faults),
    )

    observations: list[TurnObservation] = []
    verdicts = []
    if warmup:
        # One discarded turn on this stack. The cold cost is the process/connection/model
        # load, not the first user message: paying it here keeps TTFT in the measured
        # turns comparable instead of adding a 5 s outlier to the first scenario.
        warm = await run_turn(
            stack.service,
            text=_WARMUP_TEXT,
            thread_id=f"{thread_id}-warmup",
            task_id=f"{run_stamp}-{scenario.id}-warmup",
            user_id=stack.user_id,
            org_id=stack.org_id,
            capture=capture,
            scenario_id=scenario.id,
            turn_index=0,
        )
        hops = warm.hops
        print(
            f"  warmup: ttft={warm.ttft_answer_ms}ms hop={hops.total_ms if hops else '—'}ms "
            f"calls={hops.llm_calls if hops else '—'} (discarded)"
        )
        if warm.error:
            print(f"  warmup error: {warm.status} {warm.error}")
        # Warmup is not part of the scenario: its calls must not inflate the measured turn.
        ledger.records.clear()
    started = time.perf_counter()
    for index, turn in enumerate(scenario.turns, start=1):
        observation = await _run_one(
            stack=stack,
            capture=capture,
            scenario=scenario,
            turn=turn,
            index=index,
            thread_id=thread_id,
            task_id=f"{run_stamp}-{scenario.id}-{index}",
        )
        observations.append(observation)
        verdicts.append(
            check_turn(
                observation,
                turn.expected,
                seeded_profile=dict(scenario.profile),
                # The thread's earlier answers, for the "did this turn re-open it" check.
                prior_answers=tuple(previous.answer_text for previous in observations[:-1]),
                max_llm_calls=scenario.max_llm_calls,
                latency_budget_ms=scenario.latency_budget_ms,
                max_cost_usd=scenario.max_cost_usd,
            ),
        )
    wall_ms = int((time.perf_counter() - started) * 1000)
    summary = ledger.summary()
    print(f"  llm: calls={summary.calls} failed={summary.failed} by_role={summary.by_role}")
    return ScenarioRun(
        scenario=scenario,
        observations=tuple(observations),
        verdicts=tuple(verdicts),
        wall_ms=wall_ms,
    )


async def _run_one(
    *,
    stack: ScenarioStack,
    capture: HopLogCapture,
    scenario: Scenario,
    turn: ScenarioTurn,
    index: int,
    thread_id: str,
    task_id: str,
) -> TurnObservation:
    observation = await run_turn(
        stack.service,
        text=turn.user,
        thread_id=thread_id,
        task_id=task_id,
        user_id=stack.user_id,
        org_id=stack.org_id,
        capture=capture,
        scenario_id=scenario.id,
        turn_index=index,
    )
    values = await read_state(stack.graph, thread_id=thread_id, task_id=task_id)
    observation.state = read_turn_state(values)
    return observation


async def _run_all(
    *,
    settings: Settings,
    files: Sequence[ScenarioFile],
    faults: tuple[FaultRule, ...],
    run_stamp: str,
    warmup: bool = False,
    repeat: int = 1,
) -> list[ScenarioRun]:
    capture = HopLogCapture()
    logging.getLogger().addHandler(capture)
    try:
        runs: list[ScenarioRun] = []
        # A sample, not one shot: ``repeat`` clones each scenario onto its own thread so the
        # per-run verdicts stay independent (a second run cannot read the first one's state).
        for sample in range(1, max(1, repeat) + 1):
            if repeat > 1:
                # A sample index, so a 20-answer table can be read back run by run.
                print(f"[sample {sample}/{repeat}]")
            for file in files:
                run = await _run_scenario(
                    file=file,
                    settings=settings,
                    capture=capture,
                    faults=faults,
                    run_stamp=f"{run_stamp}-r{sample}" if repeat > 1 else run_stamp,
                    warmup=warmup,
                )
                print(render_console(run))
                runs.append(run)
        return runs
    finally:
        logging.getLogger().removeHandler(capture)


async def _run_probe(
    *,
    settings: Settings,
    text: str,
    faults: tuple[FaultRule, ...],
    run_stamp: str,
) -> list[ScenarioRun]:
    scenario = Scenario(
        id="probe-ad-hoc",
        title="Пробный ход",
        category="social",
        locale="ru-RU",
        synthetic=True,
        description="Один пробный ход раннера: ответ без заранее заданных правил.",
        turns=(ScenarioTurn(user=text, expected=ExpectedTurn()),),
    )
    capture = HopLogCapture()
    logging.getLogger().addHandler(capture)
    ledger = CallLedger()
    try:
        stack = await build_scenario_stack(
            settings,
            ledger=ledger,
            user_id="scenario-user-probe",
            org_id="scenario-org",
            faults=faults,
            allow_faults=bool(faults),
        )
        started = time.perf_counter()
        observation = await _run_one(
            stack=stack,
            capture=capture,
            scenario=scenario,
            turn=scenario.turns[0],
            index=1,
            thread_id=f"scenario-probe-{run_stamp}",
            task_id=f"{run_stamp}-probe-1",
        )
        verdict = check_turn(observation, scenario.turns[0].expected, seeded_profile={})
        run = ScenarioRun(
            scenario=scenario,
            observations=(observation,),
            verdicts=(verdict,),
            wall_ms=int((time.perf_counter() - started) * 1000),
        )
        summary = ledger.summary()
        print(render_console(run))
        print(f"  llm: calls={summary.calls} failed={summary.failed} by_role={summary.by_role}")
        return [run]
    finally:
        logging.getLogger().removeHandler(capture)


def _load_baseline(path: Path) -> FixtureBaseline | None:
    if not path.is_file():
        print(f"baseline: {path.name} not found — latency comparison skipped")
        return None
    return load_fixture_baseline(path)


def _filter(
    files: Sequence[ScenarioFile],
    *,
    categories: Sequence[str],
    scenario_id: str,
) -> list[ScenarioFile]:
    wanted = set(categories)
    selected = [
        file
        for file in files
        if (not wanted or file.scenario.category in wanted) and (not scenario_id or file.scenario.id == scenario_id)
    ]
    if scenario_id and not selected:
        print(f"no scenario with id {scenario_id!r}")
    return selected


def _spoken_answers(runs: Sequence[ScenarioRun]) -> list[str]:
    """Answers of the turns a scenario marked ``spoken`` — the sample for closing diversity."""
    answers: list[str] = []
    for run in runs:
        turns = run.scenario.turns
        for index, observation in enumerate(run.observations):
            if index < len(turns) and turns[index].expected.spoken:
                answers.append(observation.answer_text)
    return answers


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    files, problems = load_scenario_dir(args.scenarios_dir)
    print(f"scenarios: {len(files)} loaded from {args.scenarios_dir}")
    if problems:
        print("scenario problems:")
        print(format_problems(problems, root=_REPO_ROOT))
        return _EXIT_SCENARIO_FAILED

    selected = _filter(files, categories=args.category, scenario_id=args.scenario_id)
    for file in selected:
        scenario = file.scenario
        print(
            f"  ok {scenario.id:<38} {scenario.category:<10} turns={len(scenario.turns)} "
            f"profile={len(scenario.profile)} latency_budget={scenario.latency_budget_ms or '—'}",
        )
    if args.check:
        return _EXIT_OK
    if not args.live:
        print("\n--check passed. Add --live --env-file env/.env to run against the gateway.")
        return _EXIT_OK
    if not selected and not args.probe:
        print("nothing to run: the filter matched no scenario")
        return _EXIT_USAGE

    faults = _parse_faults(args.inject)
    if faults:
        print(f"faults: {[f'{rule.role}:{rule.kind}x{rule.times}' for rule in faults]} (runner-only)")
        os.environ["PALATIUM_SCENARIO_FAULTS"] = "1"
    # Written into ``run_meta.json`` after the run: empty means the gateway cache stood.
    cache_bypass = ""
    # Same for the judged-turn probe: empty means the Critic was never forced to ask.
    judged_turn = ""
    if args.experiment:
        # Runner-only substitutions: the product files are not edited, the live turn is
        # fed a different input. Announced so an artifact is never mistaken for product.
        from scenario_experiments import (
            CACHE_BYPASS_MARKER,
            EXPERIMENTS_ENV,
            JUDGED_TURN_MARKER,
            ExperimentRefusedError,
            install_cache_bypass,
            install_formatter_temperature,
            install_formatter_tier,
            install_prior_said,
            install_prompt_ablation,
            install_worker_confidence,
        )

        os.environ[EXPERIMENTS_ENV] = "1"
        scope: set[str] = {"social"} if args.probe else {str(file.scenario.category) for file in selected}
        for name in args.experiment:
            try:
                if name == "prior-said":
                    install_prior_said(allow=True)
                elif name == "cache-bypass":
                    install_cache_bypass(allow=True)
                    # Recorded in run_meta.json: a latency capture is only calibratable
                    # when the artifact itself says the gateway cache was off (D10-ка).
                    cache_bypass = CACHE_BYPASS_MARKER
                elif name == "ablate-social-rule":
                    install_prompt_ablation(allow=True)
                elif name.startswith("formatter-tier="):
                    install_formatter_tier(name.split("=", 1)[1], allow=True)
                elif name.startswith("formatter-temperature="):
                    install_formatter_temperature(
                        float(name.split("=", 1)[1]),
                        allow=True,
                        categories=scope,
                    )
                elif name.startswith("judged-turn="):
                    install_worker_confidence(
                        float(name.split("=", 1)[1]),
                        allow=True,
                        categories=scope,
                    )
                    # Recorded in run_meta.json: the judge call is *forced*, so its p95 is a
                    # deliberate measurement of the expensive route, not a wild observation.
                    judged_turn = JUDGED_TURN_MARKER
                else:
                    print(
                        f"unknown experiment {name!r}: prior-said|ablate-social-rule|cache-bypass|"
                        "formatter-tier=small|mid|formatter-temperature=<float>|judged-turn=<float>"
                    )
                    return _EXIT_USAGE
            except (ExperimentRefusedError, ValueError) as exc:
                print(f"experiment {name!r} refused: {exc}")
                return _EXIT_USAGE
        print(f"experiments: {args.experiment} (runner-only input substitution)")

    settings = _prepare_settings(args.env_file)
    _assert_local_gateway(settings)

    run_stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = args.out_dir or (_DEFAULT_ARTIFACTS / run_stamp)
    started_at = datetime.now(UTC)
    log_path = _redirect_logs_to_file(out_dir)
    print(f"logs: {log_path.name} (JSON lines; the console keeps only the report)")

    if args.probe:
        runs = asyncio.run(_run_probe(settings=settings, text=args.probe, faults=faults, run_stamp=run_stamp))
    else:
        runs = asyncio.run(
            _run_all(
                settings=settings,
                files=selected,
                faults=faults,
                run_stamp=run_stamp,
                warmup=args.warmup,
                repeat=args.repeat,
            )
        )

    baseline = _load_baseline(args.baseline)
    if baseline is not None:
        print(render_baseline_table(runs, baseline))
        print()
    print(render_summary(runs))
    liveness = check_closing_diversity(_spoken_answers(runs))
    print(f"liveness: {liveness.detail}")

    paths = write_run_artifacts(out_dir, runs, baseline, liveness=liveness)
    meta_path = _write_run_meta(
        out_dir,
        settings=settings,
        cache_bypass=cache_bypass,
        judged_turn=judged_turn,
        experiments=args.experiment,
        categories={file.scenario.category for file in selected},
        repeat=args.repeat,
        warmup=args.warmup,
        started_at=started_at,
    )
    print()
    print(f"artifacts: {out_dir}")
    for name, path in paths.items():
        print(f"  {name}: {path.name}")
    print(f"  meta: {meta_path.name} (cache_bypass={bool(cache_bypass)}, forced_judge={bool(judged_turn)})")
    return _EXIT_OK if all(run.passed for run in runs) and liveness.outcome != "fail" else _EXIT_SCENARIO_FAILED


if __name__ == "__main__":
    sys.exit(main())
