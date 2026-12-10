#!/usr/bin/env python3
# scripts/run_p8_diagnosis.py

r"""P8 phase 0 — reproduce the live dialogs and record the route of every turn.

Real graph, real gateway model; storage / MCP / attachments are in-process. The script
records *decisions* (``P8Turn``), never invents one: a turn that fails is a measurement.

    uv run python scripts/run_p8_diagnosis.py --dialogs d13 d06 d07 d11 \
        --states no_file --sed-modes valid expired --runs 5

    uv run python scripts/run_p8_diagnosis.py --only-summary

The TTL axis is exercised in-process (``EDMS_SED_BEARER_TTL_CAP=20``) and never written
to ``env/`` — the harness owns the clock, the product config does not.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys

from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from scenario_observe import HopLogCapture, read_state, run_turn  # noqa: E402
from scenario_ports import CallLedger  # noqa: E402
from scenario_stack import ScenarioLLMFactory, build_scenario_stack, configure_logging, load_env_file  # noqa: E402

from palatium_ai.application.agents.evals.agent_p8.diagnosis import (  # noqa: E402
    P8_DIALOGS,
    P8_ME,
    P8_SED_MODES,
    DialogRunP8,
    build_fixtures,
    dialog_by_id,
    profile_seed,
    run_dialog,
    state_by_id,
)
from palatium_ai.core.config.settings import Settings  # noqa: E402

BOUNDED_FLAG_ENV = "ORCHESTRATION_BOUNDED_TOOL_SELECTION"
TTL_CAP_ENV = "EDMS_SED_BEARER_TTL_CAP"
TTL_CAP_SECONDS = "20"


class SoftHopLogCapture(HopLogCapture):
    """Diagnosis tolerates a missing hop record; it never fabricates one."""

    def require_json_logs(self) -> None:
        return


def _prepare_settings(env_file: Path) -> Settings:
    os.environ["LOG_JSON"] = "1"
    os.environ["RESPONSE_CACHE_ENABLED"] = "false"
    os.environ.setdefault("MCP_SERVERS", "")
    os.environ[BOUNDED_FLAG_ENV] = "false"
    # Harness-only clock: a 20 s cap forces the expired state inside one run. It is set
    # in this process only, never in env templates or config files.
    os.environ[TTL_CAP_ENV] = TTL_CAP_SECONDS
    load_env_file(env_file)
    settings = Settings()
    configure_logging(settings)
    return settings


async def _run_one(*, settings: Settings, state_id: str, dialog_id: str, sed_mode: str, run: int) -> DialogRunP8:
    state = state_by_id(state_id)
    dialog = dialog_by_id(dialog_id)
    fixtures = await build_fixtures()
    ledger = CallLedger()
    factory = ScenarioLLMFactory(settings, ledger=ledger)
    stack = await build_scenario_stack(
        settings,
        ledger=ledger,
        user_id=P8_ME.user_id,
        org_id=P8_ME.org_id,
        profile=profile_seed(),
        mcp_registry=fixtures.mcp,
        attachment_service=fixtures.attachments,
        llm_factory=factory,
    )
    return await run_dialog(
        service=stack.service,
        graph=stack.graph,
        state=state,
        dialog=dialog,
        sed_mode=sed_mode,  # type: ignore[arg-type]  # argparse gives str; values are the closed literal set
        run=run,
        fixtures=fixtures,
        read_state=read_state,
        turn_runner=run_turn,
        hop_capture_cls=SoftHopLogCapture,
    )


def _artifact_name(dialog_id: str, state_id: str, sed_mode: str, run: int) -> str:
    return f"{dialog_id}__{state_id}__{sed_mode}__r{run}.json"


def _slot(text: str) -> str:
    return f"{len(text)}:{hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]}"


def _write(result: DialogRunP8, root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / _artifact_name(result.dialog_id, result.state_id, result.sed_mode, result.run)
    path.write_bytes((json.dumps(result.payload(), ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return path


def load_runs(root: Path) -> list[dict[str, object]]:
    runs: list[dict[str, object]] = []
    for path in sorted(root.glob("*.json")):
        if path.name == "manifest.json":
            continue
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and raw.get("source") == "agent_p8_diagnosis":
            runs.append(raw)
    return runs


def _turns(raw: dict[str, object]) -> list[dict[str, object]]:
    turns = raw.get("turns")
    if not isinstance(turns, list):
        return []
    return [turn for turn in turns if isinstance(turn, dict) and turn.get("phase", "dialog") == "dialog"]


def _share(values: list[dict[str, object]], key: str) -> str:
    if not values:
        return "0/0"
    hits = sum(1 for value in values if value.get(key))
    return f"{hits}/{len(values)}"


def _mean(values: list[dict[str, object]], key: str) -> str:
    numbers: list[float] = []
    for value in values:
        raw = value.get(key)
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            numbers.append(float(raw))
    return f"{sum(numbers) / len(numbers):.1f}" if numbers else "—"


def summary(runs: list[dict[str, object]]) -> str:
    groups: dict[tuple[str, str, str], list[dict[str, object]]] = defaultdict(list)
    for raw in runs:
        key = (str(raw.get("dialog_id") or ""), str(raw.get("state_id") or ""), str(raw.get("sed_mode") or ""))
        groups[key].extend(_turns(raw))

    header = (
        "| dialog | state | sed | n | tool called | tool error | «нет данных» | honest auth | "
        "provenance verified | review | id leak | contacts | resume label in ask | LLM calls | ms |"
    )
    lines = [header, "| " + " | ".join(["---"] * 15) + " |"]
    for (dialog_id, state_id, sed_mode), turns in sorted(groups.items()):
        verified = sum(1 for turn in turns if turn.get("provenance") == "verified")
        lines.append(
            "| "
            + " | ".join(
                [
                    dialog_id,
                    state_id,
                    sed_mode,
                    str(len(turns)),
                    _share(turns, "tools"),
                    _share(turns, "tool_errors"),
                    _share(turns, "answer_reports_no_data"),
                    _share(turns, "answer_reports_auth"),
                    f"{verified}/{len(turns)}",
                    _share(turns, "requires_review"),
                    _share(turns, "has_employee_id"),
                    _share(turns, "shows_stub_phone"),
                    _share(turns, "rewritten_carries_resume"),
                    _mean(turns, "llm_calls"),
                    _mean(turns, "wall_ms"),
                ]
            )
            + " |"
        )
    return "\n".join(lines)


def _manifest(root: Path, expected: int) -> dict[str, object]:
    files = sorted(path for path in root.glob("*.json") if path.name != "manifest.json")
    digests = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in files}
    payload: dict[str, object] = {
        "schema": "agent_p8_diagnosis_dataset/1",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "file_count": len(files),
        "expected_file_count": expected,
        "files": digests,
    }
    payload["set_sha256"] = hashlib.sha256(json.dumps(digests, sort_keys=True).encode("utf-8")).hexdigest()
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--states", nargs="*", default=["thread_files", "no_file"])
    parser.add_argument(
        "--dialogs",
        nargs="*",
        default=[dialog.dialog_id for dialog in P8_DIALOGS if dialog.reproducible],
    )
    parser.add_argument("--sed-modes", nargs="*", default=list(P8_SED_MODES))
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument(
        "--run-start",
        type=int,
        default=1,
        help=(
            "First run index to execute (default 1). Splitting one dialog's five runs across "
            "two invocations keeps every recorded run; it changes neither the dialog nor the "
            "count, so a sliced measure is the same measure."
        ),
    )
    parser.add_argument("--env-file", type=Path, default=Path("env/.env"))
    parser.add_argument("--write-json-dir", type=Path, default=Path("tests/fixtures/agent_p8/diagnosis"))
    parser.add_argument("--only-summary", action="store_true", help="Skip live runs; summarize what is on disk")
    args = parser.parse_args(argv)

    if args.only_summary:
        print(summary(load_runs(args.write_json_dir)))
        return 0
    if args.runs < 1:
        print("--runs must be >= 1", file=sys.stderr)
        return 2
    if args.run_start < 1:
        print("--run-start must be >= 1", file=sys.stderr)
        return 2

    settings = _prepare_settings(args.env_file.resolve())
    root = args.write_json_dir
    root.mkdir(parents=True, exist_ok=True)
    expected = 0
    failures = 0
    for dialog_id in args.dialogs:
        dialog = dialog_by_id(dialog_id)
        if not dialog.reproducible:
            print(f"skip {dialog_id}: no recorded user text", file=sys.stderr)
            continue
        for state_id in args.states:
            for sed_mode in args.sed_modes:
                for run in range(args.run_start, args.run_start + args.runs):
                    expected += 1
                    print(f"→ {dialog_id} / {state_id} / {sed_mode} run {run}/{args.runs}", file=sys.stderr)
                    result = asyncio.run(
                        _run_one(
                            settings=settings,
                            state_id=state_id,
                            dialog_id=dialog_id,
                            sed_mode=sed_mode,
                            run=run,
                        )
                    )
                    path = _write(result, root)
                    for turn in result.turns:
                        print(
                            f"  t{turn.base.turn} kind={turn.base.task_kind or '-'} "
                            f"src={turn.base.answer_source or '-'} tools={','.join(turn.base.tools) or '-'} "
                            f"err={','.join(turn.tool_errors) or '-'} prov={turn.provenance or '-'} "
                            f"review={turn.base.requires_review} calls={turn.base.llm_calls} "
                            f"ms={turn.wall_ms} :: {turn.base.answer_text[:100]!r}",
                            file=sys.stderr,
                        )
                    if result.error:
                        failures += 1
                        print(f"  harness_error={result.error}", file=sys.stderr)
                    print(f"  wrote {path}", file=sys.stderr)

    manifest = _manifest(root, expected=expected)
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"files={manifest['file_count']}/{expected} failures={failures} manifest sha256={manifest['set_sha256']}")
    print(summary(load_runs(root)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
