#!/usr/bin/env python3
# scripts/run_agent_h_live.py

"""P5 part 1/2 — live H1–H20 harness through the real IntentService graph.

Externals only: stub EDMS MCP over the synthetic H document set, stub attachments,
in-memory profile + synthetic me. The LLM is the real gateway adapter.

    uv run python scripts/run_agent_h_live.py --mode live --runs 5 \
        --write docs/AGENT_H_BASELINE.md

``--bounded`` flips ``ORCHESTRATION_BOUNDED_TOOL_SELECTION`` for the run (part 2
comparison). Without it the shipped pipeline is measured. The flag never changes the
graders: both arms are graded by ``agent_h_eval``.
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

from scenario_observe import HopLogCapture, run_turn  # noqa: E402
from scenario_ports import CallLedger  # noqa: E402
from scenario_stack import (  # noqa: E402
    ScenarioLLMFactory,
    build_scenario_stack,
    configure_logging,
    load_env_file,
    pin_tier_model,
)

from palatium_ai.application.agents.evals.agent_h.live_runner import (  # noqa: E402
    HLiveCaseResult,
    HLiveRunMeta,
    RunArm,
    load_results_from_disk,
    run_one_case,
    select_cases,
    write_live_trajectory,
)
from palatium_ai.application.agents.evals.agent_h.report import (  # noqa: E402
    render_arm_comparison,
    render_h_baseline_markdown,
)
from palatium_ai.application.agents.evals.agent_h.suite import H_SUITE_DEV, HSuite, suite_by_name  # noqa: E402
from palatium_ai.core.config.settings import Settings  # noqa: E402

#: Opt-in flag read by the product; the harness only sets the env var.
BOUNDED_FLAG_ENV = "ORCHESTRATION_BOUNDED_TOOL_SELECTION"

_ACTIVE_ARM: RunArm = "pipeline"


class SoftHopLogCapture(HopLogCapture):
    """H grades answers/tools; missing hop JSON must not abort the run."""

    def require_json_logs(self) -> None:
        return


def _prepare_settings(env_file: Path, *, bounded: bool, tier_model: str | None = None) -> Settings:
    os.environ["LOG_JSON"] = "1"
    os.environ["RESPONSE_CACHE_ENABLED"] = "false"
    os.environ.setdefault("MCP_SERVERS", "")
    os.environ[BOUNDED_FLAG_ENV] = "true" if bounded else "false"
    loaded = load_env_file(env_file)
    # Harness-only tier pin (owner decision 5): inside this process, never exported.
    pin_tier_model(tier_model)
    print(
        f"env: {env_file.name} supplied {len(loaded)} missing key(s); {BOUNDED_FLAG_ENV}={os.environ[BOUNDED_FLAG_ENV]}",
        file=sys.stderr,
    )
    settings = Settings()
    configure_logging(settings)
    return settings


def _model_label(settings: Settings) -> str:
    llm = settings.llm
    tier = llm.tier_small_model or llm.gateway.default_model
    return f"{llm.default_provider}/{tier}"


async def _run_all(
    *,
    settings: Settings,
    runs: int,
    case_ids: list[str] | None,
    write_trajectories: bool,
    arm: RunArm,
    bounded_flag: bool,
    suite: HSuite = H_SUITE_DEV,
) -> tuple[list[HLiveCaseResult], HLiveRunMeta]:
    cases = select_cases(case_ids, suite=suite)
    results: list[HLiveCaseResult] = []
    for case in cases:
        for run_index in range(1, runs + 1):
            print(f"→ {case.case_id} run {run_index}/{runs} arm={arm} suite={suite.name}", file=sys.stderr)
            result = await run_one_case(
                case=case,
                run_index=run_index,
                settings=settings,
                arm=arm,
                build_stack=build_scenario_stack,
                run_turn=run_turn,
                hop_capture_cls=SoftHopLogCapture,
                call_ledger_cls=CallLedger,
                llm_factory_cls=ScenarioLLMFactory,
                bounded_flag=bounded_flag,
                suite=suite,
            )
            status = "PASS" if result.metrics.success else "RED"
            print(
                f"  {status} tools={result.metrics.tool_calls} tokens={result.token_total} "
                f"calls={result.llm_calls} class={result.metrics.red_class or '-'} "
                f":: {'; '.join(result.metrics.reasons)}",
                file=sys.stderr,
            )
            if result.error:
                print(f"  harness_error={result.error}", file=sys.stderr)
            if result.answer_excerpt:
                print(f"  answer: {result.answer_excerpt}", file=sys.stderr)
            if write_trajectories:
                path = write_live_trajectory(result)
                print(f"  wrote {path}", file=sys.stderr)
            results.append(result)

    meta = HLiveRunMeta(
        arm=arm,
        model_label=_model_label(settings),
        gateway_base=settings.llm.gateway.base_url,
        default_provider=str(settings.llm.default_provider),
        runs=runs,
        cases=tuple(case.case_id for case in cases),
        bounded_flag=bounded_flag,
    )
    return results, meta


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("live", "from-trajectories"), default="live")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument(
        "--suite",
        choices=("dev", "test", "heldout"),
        default="dev",
        help="dev = frozen H1–H20, test = frozen H21–H40, heldout = frozen H41–H60 (final check only)",
    )
    parser.add_argument("--cases", nargs="*", default=None, help="Subset, e.g. H1 H19")
    parser.add_argument("--env-file", type=Path, default=Path("env/.env"))
    parser.add_argument(
        "--tier-model",
        default=None,
        help="Pin every LLM tier to this gateway alias inside this process (e.g. tier-frontier)",
    )
    parser.add_argument("--write", type=Path, default=None, help="Write the markdown report here")
    parser.add_argument(
        "--bounded",
        action="store_true",
        help=f"Set {BOUNDED_FLAG_ENV}=true for this arm (P5 part 2)",
    )
    parser.add_argument("--write-trajectories", action="store_true")
    parser.add_argument(
        "--compare",
        type=Path,
        default=None,
        help="Write a pipeline-vs-bounded table; requires both arms on disk (--write-trajectories)",
    )
    args = parser.parse_args(argv)

    suite = suite_by_name(args.suite)
    arm: RunArm = "bounded" if args.bounded else "pipeline"

    if args.mode == "from-trajectories":
        pipeline = load_results_from_disk(arm="pipeline", suite=suite)
        bounded = load_results_from_disk(arm="bounded", suite=suite)
        if args.compare is not None:
            if not pipeline or not bounded:
                print("compare needs both arms persisted under tests/fixtures/agent_h/trajectories/live/", file=sys.stderr)
                return 2
            meta_pipeline = HLiveRunMeta(
                arm="pipeline",
                model_label="from recorded trajectories",
                gateway_base="n/a",
                default_provider="n/a",
                runs=max(result.run_index for result in pipeline),
                cases=tuple(sorted({result.case_id for result in pipeline})),
                bounded_flag=False,
            )
            meta_bounded = HLiveRunMeta(
                arm="bounded",
                model_label="from recorded trajectories",
                gateway_base="n/a",
                default_provider="n/a",
                runs=max(result.run_index for result in bounded),
                cases=tuple(sorted({result.case_id for result in bounded})),
                bounded_flag=True,
            )
            report = render_arm_comparison(pipeline, bounded, pipeline_meta=meta_pipeline, bounded_meta=meta_bounded, suite=suite)
            args.compare.parent.mkdir(parents=True, exist_ok=True)
            args.compare.write_text(report, encoding="utf-8")
            print(f"wrote comparison: {args.compare}")
            return 0
        chosen = bounded if arm == "bounded" else pipeline
        if not chosen:
            print("no persisted H trajectories found", file=sys.stderr)
            return 2
        meta = HLiveRunMeta(
            arm=arm,
            model_label="from recorded trajectories",
            gateway_base="n/a",
            default_provider="n/a",
            runs=max(result.run_index for result in chosen),
            cases=tuple(sorted({result.case_id for result in chosen})),
            bounded_flag=arm == "bounded",
        )
        report = render_h_baseline_markdown(chosen, meta=meta, suite=suite)
        if args.write is not None:
            args.write.parent.mkdir(parents=True, exist_ok=True)
            args.write.write_text(report, encoding="utf-8")
            print(f"wrote {args.write}")
        else:
            print(report)
        return 0

    settings = _prepare_settings(args.env_file.resolve(), bounded=args.bounded, tier_model=args.tier_model)
    results, meta = asyncio.run(
        _run_all(
            settings=settings,
            runs=args.runs,
            case_ids=args.cases,
            write_trajectories=args.write_trajectories,
            arm=arm,
            bounded_flag=bool(settings.orchestration.bounded_tool_selection),
            suite=suite,
        )
    )
    red = sum(1 for result in results if not result.metrics.success)
    print(f"graded={len(results)} red={red} green={len(results) - red} runs_per_case={args.runs} arm={arm} suite={suite.name}")

    if args.compare is not None:
        pipeline = load_results_from_disk(arm="pipeline", suite=suite)
        bounded = load_results_from_disk(arm="bounded", suite=suite)
        if pipeline and bounded:
            meta_pipeline = HLiveRunMeta(
                arm="pipeline",
                model_label=meta.model_label,
                gateway_base=meta.gateway_base,
                default_provider=meta.default_provider,
                runs=max(result.run_index for result in pipeline),
                cases=tuple(sorted({result.case_id for result in pipeline})),
                bounded_flag=False,
            )
            meta_bounded = HLiveRunMeta(
                arm="bounded",
                model_label=meta.model_label,
                gateway_base=meta.gateway_base,
                default_provider=meta.default_provider,
                runs=max(result.run_index for result in bounded),
                cases=tuple(sorted({result.case_id for result in bounded})),
                bounded_flag=True,
            )
            report = render_arm_comparison(pipeline, bounded, pipeline_meta=meta_pipeline, bounded_meta=meta_bounded, suite=suite)
            args.compare.parent.mkdir(parents=True, exist_ok=True)
            args.compare.write_text(report, encoding="utf-8")
            print(f"wrote comparison: {args.compare}")

    report = render_h_baseline_markdown(results, meta=meta, suite=suite)
    if args.write is not None:
        args.write.parent.mkdir(parents=True, exist_ok=True)
        args.write.write_text(report, encoding="utf-8")
        print(f"wrote {args.write}")
    else:
        print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
