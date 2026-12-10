#!/usr/bin/env python3
# scripts/run_p9_diagnosis.py

r"""P9 phase 0 — reproduce the dialog-competence dialogs and run the frozen Agent-D set.

Real graph, real gateway model; storage / MCP / attachments are in-process. The script
records decisions, never invents one: a failed turn is a measurement.

    uv run python scripts/run_p9_diagnosis.py --dialogs d01 d02 --runs 5
    uv run python scripts/run_p9_diagnosis.py --dataset d --split test --runs 5
    uv run python scripts/run_p9_diagnosis.py --only-summary

The SED TTL axis is exercised only for the dialogs whose ``sed_modes`` include
``expired``; ``EDMS_SED_BEARER_TTL_CAP`` is set in this process and never in ``env/``.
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
from scenario_stack import (  # noqa: E402
    ScenarioLLMFactory,
    build_scenario_stack,
    configure_logging,
    load_env_file,
    pin_tier_model,
)

from palatium_ai.application.agents.evals.agent_p8.diagnosis import P8_ME, profile_seed  # noqa: E402
from palatium_ai.application.agents.evals.agent_p9.dataset import (  # noqa: E402
    D_DEV,
    D_DIALOGS,
    D_TEST,
    dialog_by_key,
)
from palatium_ai.application.agents.evals.agent_p9.diagnosis import (  # noqa: E402
    P9_DIALOGS,
    DialogRunP9,
    P9Dialog,
    build_fixtures,
    dialog_by_id,
    run_dialog,
)
from palatium_ai.core.config.settings import Settings  # noqa: E402

BOUNDED_FLAG_ENV = "ORCHESTRATION_BOUNDED_TOOL_SELECTION"
TTL_CAP_ENV = "EDMS_SED_BEARER_TTL_CAP"
TTL_CAP_SECONDS = "20"


class SoftHopLogCapture(HopLogCapture):
    """Diagnosis tolerates a missing hop record; it never fabricates one."""

    def require_json_logs(self) -> None:
        return


def _prepare_settings(env_file: Path, *, tier_model: str | None = None) -> Settings:
    os.environ["LOG_JSON"] = "1"
    os.environ["RESPONSE_CACHE_ENABLED"] = "false"
    os.environ.setdefault("MCP_SERVERS", "")
    os.environ[BOUNDED_FLAG_ENV] = "false"
    # Harness-only clock: a 20 s cap forces the expired state inside one run. It is set
    # in this process only, never in env templates or config files.
    os.environ[TTL_CAP_ENV] = TTL_CAP_SECONDS
    load_env_file(env_file)
    # Harness-only tier pin (owner decision 5): inside this process, never exported.
    pin_tier_model(tier_model)
    settings = Settings()
    configure_logging(settings)
    return settings


async def _run_one(*, settings: Settings, dialog: P9Dialog, sed_mode: str, run: int) -> DialogRunP9:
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
        dialog=dialog,
        sed_mode=sed_mode,
        run=run,
        fixtures=fixtures,
        read_state=read_state,
        turn_runner=run_turn,
        hop_capture_cls=SoftHopLogCapture,
    )


def _artifact_name(dialog_id: str, state_id: str, sed_mode: str, run: int) -> str:
    return f"{dialog_id}__{state_id}__{sed_mode}__r{run}.json"


def _write(result: DialogRunP9, root: Path) -> Path:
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
        if isinstance(raw, dict) and raw.get("source") == "agent_p9_diagnosis":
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
        "| dialog | state | sed | n | tools | tool err | source | src cards | review | invented files | "
        "[n] | dup prev | payload refusal | attach advice | informal | entity cards | path | LLM | ms |"
    )
    lines = [header, "| " + " | ".join(["---"] * 19) + " |"]
    for (dialog_id, state_id, sed_mode), turns in sorted(groups.items()):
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
                    ",".join(sorted({str(turn.get("answer_source") or "-") for turn in turns})),
                    _share(turns, "source_cards"),
                    _share(turns, "requires_review"),
                    _share(turns, "invented_files"),
                    _share(turns, "raw_markers"),
                    _share(turns, "duplicate_prev"),
                    _share(turns, "payload_refusal"),
                    _share(turns, "advises_attach_file"),
                    _share(turns, "informality_hits"),
                    _share(turns, "entity_cards"),
                    ",".join(sorted({str(turn.get("answer_path") or "-") for turn in turns})),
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
        "schema": "agent_p9_diagnosis_dataset/1",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "file_count": len(files),
        "expected_file_count": expected,
        "files": digests,
    }
    payload["set_sha256"] = hashlib.sha256(json.dumps(digests, sort_keys=True).encode("utf-8")).hexdigest()
    return payload


def _selected_dialogs(ids: list[str], *, dataset: str, split: str) -> list[P9Dialog]:
    if dataset == "d":
        if ids:
            return [dialog_by_key(dialog_id).as_p9_dialog() for dialog_id in ids]
        pool = D_DEV if split == "dev" else D_TEST if split == "test" else D_DIALOGS
        return [dialog.as_p9_dialog() for dialog in pool]
    if ids:
        return [dialog_by_id(dialog_id) for dialog_id in ids]
    return list(P9_DIALOGS)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", choices=("p9", "d"), default="p9", help="p9 diagnosis or frozen Agent-D")
    parser.add_argument("--split", choices=("dev", "test", "all"), default="all", help="Agent-D split")
    parser.add_argument("--dialogs", nargs="*", default=[], help="default: all twelve (p9) / the split (d)")
    parser.add_argument("--sed-modes", nargs="*", default=None, help="override the per-dialog modes")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--run-start", type=int, default=1)
    parser.add_argument("--env-file", type=Path, default=Path("env/.env"))
    parser.add_argument("--write-json-dir", type=Path, default=None, help="default: fixtures/agent_p9|agent_d")
    parser.add_argument("--only-summary", action="store_true", help="Skip live runs; summarize what is on disk")
    parser.add_argument(
        "--tier-model",
        default=None,
        help="Pin every LLM tier to this gateway alias inside this process (e.g. tier-frontier)",
    )
    args = parser.parse_args(argv)
    root = args.write_json_dir or Path("tests/fixtures/agent_d" if args.dataset == "d" else "tests/fixtures/agent_p9/diagnosis")

    if args.only_summary:
        print(summary(load_runs(root)))
        return 0
    if args.runs < 1:
        print("--runs must be >= 1", file=sys.stderr)
        return 2
    if args.run_start < 1:
        print("--run-start must be >= 1", file=sys.stderr)
        return 2

    settings = _prepare_settings(args.env_file.resolve(), tier_model=args.tier_model)
    root.mkdir(parents=True, exist_ok=True)
    dialogs = _selected_dialogs(args.dialogs, dataset=args.dataset, split=args.split)
    modes_override = tuple(args.sed_modes) if args.sed_modes else None
    expected = 0
    failures = 0
    for dialog in dialogs:
        modes = modes_override or dialog.sed_modes
        for sed_mode in modes:
            for run in range(args.run_start, args.run_start + args.runs):
                expected += 1
                print(f"→ {dialog.dialog_id} / {dialog.state_id} / {sed_mode} run {run}/{args.runs}", file=sys.stderr)
                result = asyncio.run(_run_one(settings=settings, dialog=dialog, sed_mode=sed_mode, run=run))
                path = _write(result, root)
                for turn in result.turns:
                    print(
                        f"  t{turn.p8.base.turn} class={turn.p8.base.intent_task_kind or '-'} "
                        f"src={turn.p8.base.answer_source or '-'} tools={','.join(turn.p8.base.tools) or '-'} "
                        f"err={','.join(turn.p8.tool_errors) or '-'} cards={','.join(turn.card_purposes) or '-'} "
                        f"dup={turn.duplicate_prev} sim={turn.similarity_prev:.2f} calls={turn.p8.base.llm_calls} "
                        f"ms={turn.p8.wall_ms} :: {turn.p8.base.answer_text[:110]!r}",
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
