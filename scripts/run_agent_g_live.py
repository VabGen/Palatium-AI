#!/usr/bin/env python3
# scripts/run_agent_g_live.py

r"""P7 step 6 — live G1–G50: a general task must stay a general task.

Same process wiring as ``scripts/run_p7_diagnosis.py``: the real graph and gateway model,
in-process MCP/attachment stubs over one synthetic lease contract, no EDMS. Each case
declares its source state, so the file is attached where a client would attach it (to a
message) and never leaks into a turn that did not upload it.

    uv run python scripts/run_agent_g_live.py --suite test --runs 5 \
        --write docs/AGENT_G_BASELINE.md --write-trajectories

``--mode from-trajectories`` re-grades what is on disk without calling the model; that is
how a report is rebuilt after a grader change (the hash then shows ``UNFROZEN``).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from scenario_observe import HopLogCapture, read_state, run_turn  # noqa: E402
from scenario_ports import CallLedger  # noqa: E402
from scenario_stack import (  # noqa: E402
    ScenarioLLMFactory,
    build_scenario_stack,
    configure_logging,
    load_env_file,
    pin_tier_model,
)

from palatium_ai.application.agents.evals.agent_g.live_runner import (  # noqa: E402
    GLiveCaseResult,
    load_results_from_disk,
    run_meta,
    run_one_case,
    select_cases,
    write_live_trajectory,
)
from palatium_ai.application.agents.evals.agent_g.report import render_g_baseline_markdown  # noqa: E402
from palatium_ai.application.agents.evals.agent_g.suite import GSuite, suite_by_name  # noqa: E402
from palatium_ai.core.config.settings import Settings  # noqa: E402

BOUNDED_FLAG_ENV = "ORCHESTRATION_BOUNDED_TOOL_SELECTION"


class SoftHopLogCapture(HopLogCapture):
    """G grades answers; a missing hop record must not abort the run."""

    def require_json_logs(self) -> None:
        return


def _prepare_settings(env_file: Path, *, tier_model: str | None = None) -> Settings:
    os.environ["LOG_JSON"] = "1"
    os.environ["RESPONSE_CACHE_ENABLED"] = "false"
    os.environ.setdefault("MCP_SERVERS", "")
    os.environ[BOUNDED_FLAG_ENV] = "false"
    loaded = load_env_file(env_file)
    # Harness-only tier pin (owner decision 5): inside this process, never exported.
    pin_tier_model(tier_model)
    print(f"env: {env_file.name} supplied {len(loaded)} missing key(s)", file=sys.stderr)
    settings = Settings()
    configure_logging(settings)
    return settings


async def _run_all(
    *,
    settings: Settings,
    runs: int,
    case_ids: list[str] | None,
    write_trajectories: bool,
    suite: GSuite,
) -> list[GLiveCaseResult]:
    cases = select_cases(case_ids, suite=suite)
    results: list[GLiveCaseResult] = []
    for case in cases:
        for run_index in range(1, runs + 1):
            print(f"→ {case.case_id} run {run_index}/{runs} suite={suite.name} state={case.state}", file=sys.stderr)
            result = await run_one_case(
                case=case,
                run_index=run_index,
                settings=settings,
                build_stack=build_scenario_stack,
                run_turn=run_turn,
                read_state=read_state,
                hop_capture_cls=SoftHopLogCapture,
                call_ledger_cls=CallLedger,
                llm_factory_cls=ScenarioLLMFactory,
                suite=suite,
            )
            status = "PASS" if result.metrics.success else "RED"
            print(
                f"  {status} chars={result.metrics.answer_chars} review={result.metrics.requires_review} "
                f"class={result.metrics.red_class or '-'} :: {'; '.join(result.metrics.reasons)}",
                file=sys.stderr,
            )
            if result.error:
                print(f"  harness_error={result.error}", file=sys.stderr)
            if result.answer_excerpt:
                print(f"  answer: {result.answer_excerpt}", file=sys.stderr)
            if write_trajectories:
                path = write_live_trajectory(result, suite=suite)
                print(f"  wrote {path}", file=sys.stderr)
            results.append(result)
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("live", "from-trajectories"), default="live")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--suite", choices=("dev", "test"), default="dev", help="dev = G1–G30, test = G31–G50")
    parser.add_argument("--cases", nargs="*", default=None, help="Subset, e.g. G1 G6")
    parser.add_argument("--env-file", type=Path, default=Path("env/.env"))
    parser.add_argument(
        "--tier-model",
        default=None,
        help="Pin every LLM tier to this gateway alias inside this process (e.g. tier-frontier)",
    )
    parser.add_argument("--write", type=Path, default=None, help="Write the markdown report here")
    parser.add_argument("--write-trajectories", action="store_true")
    args = parser.parse_args(argv)

    suite: GSuite = suite_by_name(args.suite)
    if not _validate_suite_name(args.suite):
        return 2

    if args.mode == "from-trajectories":
        results = load_results_from_disk(suite=suite)
        if not results:
            print("no persisted G trajectories found", file=sys.stderr)
            return 2
        report = render_g_baseline_markdown(results, suite=suite)
        if args.write is not None:
            args.write.parent.mkdir(parents=True, exist_ok=True)
            args.write.write_text(report, encoding="utf-8")
            print(f"wrote {args.write}")
        else:
            print(report)
        return 0

    settings = _prepare_settings(args.env_file.resolve(), tier_model=args.tier_model)
    results = asyncio.run(
        _run_all(
            settings=settings,
            runs=args.runs,
            case_ids=args.cases,
            write_trajectories=args.write_trajectories,
            suite=suite,
        )
    )
    red = sum(1 for result in results if not result.metrics.success)
    print(f"graded={len(results)} red={red} green={len(results) - red} runs_per_case={args.runs} suite={suite.name}")

    meta = run_meta(
        settings=settings,
        runs=args.runs,
        cases=tuple(case.case_id for case in select_cases(args.cases, suite=suite)),
        suite=suite,
    )
    report = render_g_baseline_markdown(results, meta=meta, suite=suite)
    if args.write is not None:
        args.write.parent.mkdir(parents=True, exist_ok=True)
        args.write.write_text(report, encoding="utf-8")
        print(f"wrote {args.write}")
    else:
        print(report)
    return 0


def _validate_suite_name(name: str) -> bool:
    try:
        suite_by_name(name)  # type: ignore[arg-type]
    except KeyError:
        print(f"unknown suite {name!r}", file=sys.stderr)
        return False
    return True


if __name__ == "__main__":
    raise SystemExit(main())
