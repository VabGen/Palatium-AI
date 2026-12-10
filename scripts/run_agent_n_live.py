#!/usr/bin/env python3
# scripts/run_agent_n_live.py

"""P1b — live Agent-N harness through the real IntentService graph.

Externals only: stub EDMS MCP (fixtures), stub attachments (87 fragments),
in-memory profile + synthetic me. LLM is real (staging gateway) unless
``--mode replay`` (CI cassettes) or ``--mode record`` (manual capture).

Does not dial SED. Does not log secrets. Does not modify orchestrator/FTL/slots.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

# scripts/ must resolve scenario_stack / scenario_observe / scenario_ports.
_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from scenario_observe import HopLogCapture, run_turn  # noqa: E402
from scenario_ports import CallLedger, TimedLLMPort  # noqa: E402
from scenario_stack import (  # noqa: E402
    ScenarioLLMFactory,
    build_scenario_stack,
    configure_logging,
    load_env_file,
    pin_tier_model,
)

from palatium_ai.application.agents.evals.agent_n.cassette_llm import (  # noqa: E402
    CassetteLLMPort,
    CassetteMode,
    CassetteStore,
)
from palatium_ai.application.agents.evals.agent_n.live_runner import (  # noqa: E402
    CASSETTES_ROOT,
    LIVE_TRAJECTORIES_ROOT,
    LiveCaseResult,
    LiveRunMeta,
    load_live_results_from_disk,
    run_one_case,
    select_cases,
    write_live_trajectory,
)
from palatium_ai.application.agents.evals.agent_n.report import (  # noqa: E402
    render_live_baseline_markdown,
    render_n_arm_comparison,
)
from palatium_ai.core.config.settings import Settings  # noqa: E402
from palatium_ai.infrastructure.llm.factory import LLMClientFactory  # noqa: E402

if TYPE_CHECKING:
    from palatium_ai.domain.agents.agent_config import AgentConfig
    from palatium_ai.domain.ports.llm import LLMPort

#: P5: the product's opt-in flag; the harness only sets the env var, never the graders.
BOUNDED_FLAG_ENV = "ORCHESTRATION_BOUNDED_TOOL_SELECTION"
BOUNDED_TRAJECTORIES_ROOT = LIVE_TRAJECTORIES_ROOT / "bounded"


class SoftHopLogCapture(HopLogCapture):
    """Agent-N grades answers/tools; hop JSON absence must not abort the run."""

    def require_json_logs(self) -> None:
        return


class AgentNCassetteLLMFactory(ScenarioLLMFactory):
    """Scenario factory + optional cassette wrap (record/replay)."""

    def __init__(
        self,
        settings: Settings,
        *,
        ledger: CallLedger,
        store: CassetteStore,
    ) -> None:
        super().__init__(settings, ledger=ledger)
        self._cassette = store

    def get_client_for_agent(self, agent_config: AgentConfig) -> LLMPort:
        # Bypass TimedLLMPort from ScenarioLLMFactory so cassette can wrap the raw adapter.
        inner = LLMClientFactory.get_client_for_agent(self, agent_config)
        port: LLMPort = inner
        if self._cassette.mode in {"record", "replay"}:
            port = CassetteLLMPort(port, self._cassette, role=agent_config.role)
        return TimedLLMPort(port, self._ledger, role=agent_config.role)


def _prepare_settings(env_file: Path, *, bounded: bool = False, tier_model: str | None = None) -> Settings:
    os.environ["LOG_JSON"] = "1"
    os.environ["RESPONSE_CACHE_ENABLED"] = "false"
    # Never let a scenario accidentally enable a live SED MCP URL from env.
    os.environ.setdefault("MCP_SERVERS", "")
    os.environ[BOUNDED_FLAG_ENV] = "true" if bounded else "false"
    loaded = load_env_file(env_file)
    # Harness-only tier pin (owner decision 5): inside this process, never exported.
    pin_tier_model(tier_model)
    print(
        f"env: {env_file.name} supplied {len(loaded)} missing key(s); LOG_JSON=1, "
        f"RESPONSE_CACHE_ENABLED=false, {BOUNDED_FLAG_ENV}={os.environ[BOUNDED_FLAG_ENV]}",
        file=sys.stderr,
    )
    settings = Settings()
    configure_logging(settings)
    return settings


def _model_label(settings: Settings) -> str:
    llm = settings.llm
    tier = llm.tier_small_model or llm.gateway.default_model
    return f"{llm.default_provider}/{tier}"


def _gateway_base(settings: Settings) -> str:
    return settings.llm.gateway.base_url


def _temperature_note() -> str:
    return "prod AgentConfig temperatures unchanged (intent/formatter/critic=0.0, supervisor=0.2, researcher/analyst/coder=0.1)"


async def _run_all(
    *,
    settings: Settings,
    mode: CassetteMode,
    runs: int,
    case_ids: list[str] | None,
    cassette_root: Path,
    write_trajectories: bool,
    bounded: bool = False,
) -> tuple[list[LiveCaseResult], LiveRunMeta]:
    cases = select_cases(case_ids)
    results: list[LiveCaseResult] = []
    for case in cases:
        for run_index in range(1, runs + 1):
            print(f"→ {case.case_id} run {run_index}/{runs} mode={mode}", file=sys.stderr)
            result = await run_one_case(
                case=case,
                run_index=run_index,
                settings=settings,
                mode=mode,
                cassette_root=cassette_root,
                build_stack=build_scenario_stack,
                run_turn=run_turn,
                hop_capture_cls=SoftHopLogCapture,
                call_ledger_cls=CallLedger,
                cassette_factory_cls=AgentNCassetteLLMFactory,
            )
            status = "PASS" if result.metrics.success else "RED"
            print(
                f"  {status} tools={result.metrics.tool_calls} "
                f"stop={result.metrics.stop_reason} :: {'; '.join(result.metrics.reasons)}",
                file=sys.stderr,
            )
            if result.error:
                print(f"  harness_error={result.error}", file=sys.stderr)
            if result.answer_excerpt:
                print(f"  answer: {result.answer_excerpt}", file=sys.stderr)
            if write_trajectories:
                root = BOUNDED_TRAJECTORIES_ROOT if bounded else LIVE_TRAJECTORIES_ROOT
                path = write_live_trajectory(result, root=root)
                print(f"  wrote {path}", file=sys.stderr)
            results.append(result)

    meta = LiveRunMeta(
        mode=mode,
        model_label=_model_label(settings),
        temperature_note=_temperature_note(),
        gateway_base=_gateway_base(settings),
        default_provider=str(settings.llm.default_provider),
        runs=runs,
        cases=tuple(case.case_id for case in cases),
        bounded_flag=bounded,
    )
    return results, meta


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode",
        choices=("live", "record", "replay"),
        default=os.environ.get("PALATIUM_AGENT_N_MODE", "replay"),
        help="live=real LLM; record=live+write cassettes; replay=CI cassettes (default)",
    )
    parser.add_argument("--runs", type=int, default=5, help="Runs per case (default 5)")
    parser.add_argument(
        "--cases",
        nargs="*",
        default=None,
        help="Optional subset, e.g. N1 N3 (default: all N1–N7)",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=Path("env/.env"),
        help="Env file for gateway keys (names loaded; values never printed)",
    )
    parser.add_argument(
        "--tier-model",
        default=None,
        help="Pin every LLM tier to this gateway alias inside this process (e.g. tier-frontier)",
    )
    parser.add_argument(
        "--cassette-root",
        type=Path,
        default=CASSETTES_ROOT,
        help="Directory for per-case run_*.jsonl cassettes",
    )
    parser.add_argument(
        "--write",
        type=Path,
        default=None,
        help="Write docs/AGENT_BASELINE.md (live table + offline lock)",
    )
    parser.add_argument(
        "--write-trajectories",
        action="store_true",
        help="Persist live trajectories under tests/fixtures/agent_n/trajectories/live/",
    )
    parser.add_argument(
        "--from-trajectories",
        action="store_true",
        help="Rebuild report from tests/fixtures/agent_n/trajectories/live/ (no LLM)",
    )
    parser.add_argument(
        "--bounded",
        action="store_true",
        help=f"P5: set {BOUNDED_FLAG_ENV}=true for this arm and persist to trajectories/live/bounded/",
    )
    parser.add_argument(
        "--compare",
        type=Path,
        default=None,
        help="P5: write the pipeline-vs-bounded table (needs both arms under tests/fixtures/agent_n/trajectories/live/)",
    )
    args = parser.parse_args(argv)
    mode: CassetteMode = args.mode  # type: ignore[assignment]

    if args.from_trajectories:
        arm_root = BOUNDED_TRAJECTORIES_ROOT if args.bounded else LIVE_TRAJECTORIES_ROOT
        results = load_live_results_from_disk(root=arm_root)
        if not results:
            print(f"no live trajectories in {arm_root}", file=sys.stderr)
            return 2
        runs = max(r.run_index for r in results)
        meta = LiveRunMeta(
            mode="replay",
            model_label="gateway/tier-small (from recorded live trajectories)",
            temperature_note=_temperature_note(),
            gateway_base="http://127.0.0.1:4000",
            default_provider="gateway",
            runs=runs,
            cases=tuple(sorted({r.case_id for r in results})),
            bounded_flag=args.bounded,
        )
        rows = [r.metrics for r in results]
        red = sum(1 for row in rows if not row.success)
        print(f"graded={len(rows)} red={red} green={len(rows) - red} from_disk={arm_root}")
        if args.compare is not None:
            pipeline = load_live_results_from_disk(root=LIVE_TRAJECTORIES_ROOT)
            bounded = load_live_results_from_disk(root=BOUNDED_TRAJECTORIES_ROOT)
            if not pipeline or not bounded:
                print("compare needs both arms on disk", file=sys.stderr)
                return 2
            args.compare.parent.mkdir(parents=True, exist_ok=True)
            args.compare.write_text(
                render_n_arm_comparison(
                    pipeline,
                    bounded,
                    pipeline_meta=meta,
                    bounded_meta=replace(meta, bounded_flag=True),
                ),
                encoding="utf-8",
            )
            print(f"wrote comparison: {args.compare}")
        report = render_live_baseline_markdown(results, meta=meta)
        if args.write is not None:
            args.write.parent.mkdir(parents=True, exist_ok=True)
            args.write.write_text(report, encoding="utf-8")
            print(f"wrote {args.write}")
        else:
            print(report)
        return 0

    if mode == "replay":
        wanted = args.cases or [c.case_id for c in select_cases(None)]
        missing = [
            f"{case_id}/run_{run_index}.jsonl"
            for case_id in wanted
            for run_index in range(1, args.runs + 1)
            if not (args.cassette_root / case_id / f"run_{run_index}.jsonl").is_file()
        ]
        if missing:
            print(
                "replay requires recorded cassettes; missing examples: "
                + ", ".join(missing[:5])
                + (f" (+{len(missing) - 5} more)" if len(missing) > 5 else "")
                + ". Record with: --mode record (gateway up).",
                file=sys.stderr,
            )
            if args.write is not None:
                # Still emit a baseline doc with offline lock + empty live notice.
                meta = LiveRunMeta(
                    mode=mode,
                    model_label="n/a (cassettes missing)",
                    temperature_note=_temperature_note(),
                    gateway_base="n/a",
                    default_provider="n/a",
                    runs=args.runs,
                    cases=tuple(wanted),
                )
                report = render_live_baseline_markdown([], meta=meta)
                args.write.parent.mkdir(parents=True, exist_ok=True)
                args.write.write_text(report, encoding="utf-8")
                print(f"wrote stub baseline (no live rows): {args.write}", file=sys.stderr)
            return 2

    settings = _prepare_settings(args.env_file.resolve(), bounded=args.bounded, tier_model=args.tier_model)
    results, meta = asyncio.run(
        _run_all(
            settings=settings,
            mode=mode,
            runs=args.runs,
            case_ids=args.cases,
            cassette_root=args.cassette_root,
            write_trajectories=args.write_trajectories,
            bounded=bool(settings.orchestration.bounded_tool_selection),
        )
    )

    rows = [r.metrics for r in results]
    red = sum(1 for row in rows if not row.success)
    print(f"graded={len(rows)} red={red} green={len(rows) - red} runs_per_case={args.runs} mode={mode}")

    if args.compare is not None:
        pipeline = load_live_results_from_disk(root=LIVE_TRAJECTORIES_ROOT)
        bounded = load_live_results_from_disk(root=BOUNDED_TRAJECTORIES_ROOT)
        if not pipeline or not bounded:
            print(
                "compare needs both arms under tests/fixtures/agent_n/trajectories/live/ "
                "(pipeline) and .../live/bounded/ (--bounded --write-trajectories)",
                file=sys.stderr,
            )
        else:
            comparison = render_n_arm_comparison(
                pipeline,
                bounded,
                pipeline_meta=LiveRunMeta(
                    mode="live",
                    model_label=meta.model_label,
                    temperature_note=meta.temperature_note,
                    gateway_base=meta.gateway_base,
                    default_provider=meta.default_provider,
                    runs=max(result.run_index for result in pipeline),
                    cases=tuple(sorted({result.case_id for result in pipeline})),
                ),
                bounded_meta=LiveRunMeta(
                    mode="live",
                    model_label=meta.model_label,
                    temperature_note=meta.temperature_note,
                    gateway_base=meta.gateway_base,
                    default_provider=meta.default_provider,
                    runs=max(result.run_index for result in bounded),
                    cases=tuple(sorted({result.case_id for result in bounded})),
                    bounded_flag=True,
                ),
            )
            args.compare.parent.mkdir(parents=True, exist_ok=True)
            args.compare.write_text(comparison, encoding="utf-8")
            print(f"wrote comparison: {args.compare}")

    report = render_live_baseline_markdown(results, meta=meta)
    if args.write is not None:
        args.write.parent.mkdir(parents=True, exist_ok=True)
        args.write.write_text(report, encoding="utf-8")
        print(f"wrote {args.write}")
    else:
        print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
