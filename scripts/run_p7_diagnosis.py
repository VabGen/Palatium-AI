#!/usr/bin/env python3
# scripts/run_p7_diagnosis.py

r"""P7 phase 0 — run the four live dialogs across reproducible composer states.

Real graph, real gateway model; only storage/MCP/attachments are in-process. No grader:
the script records what each node decided (``TurnDiagnosis``) so the diagnosis report can
name a cause instead of a symptom.

    uv run python scripts/run_p7_diagnosis.py --runs 5 \\
        --states attachments thread_file no_file --dialogs live code widget objection prior \\
        --write-json-dir tests/fixtures/agent_p7/diagnosis

``--summary`` prints the aggregate table used in ``docs/AGENT_P7_DIAGNOSIS.md``.

Artifacts are written into a staging directory and swapped into ``--write-json-dir`` only
after the full matrix finished: a crashed run leaves the previous dataset untouched. Every
published set carries ``manifest.json`` (coverage, per-file digests, set digest), and
``--only-summary`` refuses to aggregate a set that does not match it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

from collections import Counter, defaultdict
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from scenario_observe import HopLogCapture, read_state, run_turn  # noqa: E402
from scenario_ports import CallLedger  # noqa: E402
from scenario_stack import ScenarioLLMFactory, build_scenario_stack, configure_logging, load_env_file  # noqa: E402

from palatium_ai.application.agents.evals.agent_p7.dataset import (  # noqa: E402
    P7DatasetError,
    artifact_name,
    build_manifest,
    expected_combos,
    expected_combos_for_groups,
    manifest_sha256,
    publish_dataset,
    reset_staging,
    verify_dataset,
    write_manifest,
)
from palatium_ai.application.agents.evals.agent_p7.diagnosis import (  # noqa: E402
    P7_DIALOGS,
    P7_ME,
    P7_STATES,
    DialogRun,
    build_fixtures,
    dialog_by_id,
    profile_seed,
    run_dialog,
    state_by_id,
)
from palatium_ai.core.config.settings import Settings  # noqa: E402

BOUNDED_FLAG_ENV = "ORCHESTRATION_BOUNDED_TOOL_SELECTION"


class SoftHopLogCapture(HopLogCapture):
    """Diagnosis tolerates a missing hop record; it never fabricates one."""

    def require_json_logs(self) -> None:
        return


def _prepare_settings(env_file: Path) -> Settings:
    os.environ["LOG_JSON"] = "1"
    os.environ["RESPONSE_CACHE_ENABLED"] = "false"
    os.environ.setdefault("MCP_SERVERS", "")
    os.environ[BOUNDED_FLAG_ENV] = "false"
    load_env_file(env_file)
    settings = Settings()
    configure_logging(settings)
    return settings


async def _run_one(
    *,
    settings: Settings,
    state_id: str,
    dialog_id: str,
    run: int,
) -> DialogRun:
    state = state_by_id(state_id)
    dialog = dialog_by_id(dialog_id)
    fixtures = await build_fixtures()
    ledger = CallLedger()
    factory = ScenarioLLMFactory(settings, ledger=ledger)
    stack = await build_scenario_stack(
        settings,
        ledger=ledger,
        user_id=P7_ME.user_id,
        org_id=P7_ME.org_id,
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
        run=run,
        attachment_id=fixtures.attachment_id if state.attaches_any_turn else None,
        tool_recorder=fixtures.mcp,
        read_state=read_state,
        turn_runner=run_turn,
        hop_capture_cls=SoftHopLogCapture,
    )


def _write(result: DialogRun, root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / artifact_name(result.state_id, result.dialog_id, result.run)
    path.write_bytes((json.dumps(result.payload(), ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return path


def load_runs(root: Path) -> list[dict[str, object]]:
    runs: list[dict[str, object]] = []
    for path in sorted(root.glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and raw.get("source") == "agent_p7_diagnosis":
            runs.append(raw)
    return runs


def _turns_of(raw: dict[str, object]) -> list[dict[str, object]]:
    turns = raw.get("turns")
    return [turn for turn in turns if isinstance(turn, dict)] if isinstance(turns, list) else []


def _dialog_turns_of(raw: dict[str, object]) -> list[dict[str, object]]:
    return [turn for turn in _turns_of(raw) if turn.get("phase", "dialog") == "dialog"]


def summary(runs: list[dict[str, object]]) -> str:
    """Aggregates the diagnosis answers: fence leak, document content, language, leaks."""
    lines: list[str] = []
    by_state: dict[str, list[dict[str, object]]] = defaultdict(list)
    for raw in runs:
        state_id = str(raw.get("state_id") or "")
        by_state[state_id].extend(_dialog_turns_of(raw))

    header = "| state | turns | fence-attached | doc-content | code/интерактив | cyrillic | leaks | review | refusal |"
    lines.append(header)
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for state in P7_STATES:
        turns = by_state.get(state.state_id, [])
        if not turns:
            continue
        total = len(turns)
        attached = sum(1 for turn in turns if _has_attachment_fence(turn))
        contract = sum(1 for turn in turns if turn.get("mentions_contract"))
        code = sum(1 for turn in turns if turn.get("has_code"))
        cyr = sum(1 for turn in turns if turn.get("answer_is_cyrillic"))
        leaks = sum(1 for turn in turns if turn.get("leaks"))
        review = sum(1 for turn in turns if turn.get("requires_review"))
        refusal = sum(1 for turn in turns if turn.get("refusal_reason"))
        lines.append(
            f"| {state.state_id} | {total} | {_pct(attached, total)} | {_pct(contract, total)} | "
            f"{_pct(code, total)} | {_pct(cyr, total)} | {_pct(leaks, total)} | {_pct(review, total)} | "
            f"{_pct(refusal, total)} |"
        )

    lines.append("")
    lines.append("Decisions by task_kind / answer_source / continuation (top rows):")
    lines.append("| state | task_kind | answer_source | continuation | n |")
    lines.append("| --- | --- | --- | --- | --- |")
    combos: Counter[tuple[str, str, str, str]] = Counter()
    for raw in runs:
        for turn in _dialog_turns_of(raw):
            combos[
                (
                    str(raw.get("state_id") or ""),
                    str(turn.get("task_kind") or ""),
                    str(turn.get("answer_source") or ""),
                    str(turn.get("continuation_kind") or ""),
                )
            ] += 1
    for (state_id, kind, source, continuation), count in combos.most_common(40):
        lines.append(f"| {state_id} | {kind} | {source} | {continuation} | {count} |")

    leaks = sorted({token for raw in runs for turn in _dialog_turns_of(raw) for token in (turn.get("leaks") or [])})
    lines.append("")
    lines.append(f"Leak tokens seen: {', '.join(leaks) if leaks else '—'}")
    return "\n".join(lines)


def _pct(part: int, total: int) -> str:
    return f"{part}/{total} ({(100 * part / total):.0f}%)" if total else "0/0"


def _has_attachment_fence(turn: dict[str, object]) -> bool:
    """A turn whose prompt carried file text — the attachment fence or its tool wrapper."""
    sources = turn.get("fence_sources") or []
    kinds = turn.get("fence_kinds") or []
    if "attachment" in kinds:
        return True
    return any("attachment:" in str(source) for source in sources)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--states", nargs="*", default=[state.state_id for state in P7_STATES])
    parser.add_argument("--dialogs", nargs="*", default=[dialog.dialog_id for dialog in P7_DIALOGS])
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--env-file", type=Path, default=Path("env/.env"))
    parser.add_argument("--write-json-dir", type=Path, default=Path("tests/fixtures/agent_p7/diagnosis"))
    parser.add_argument("--summary", action="store_true", help="Print the aggregate table from recorded runs")
    parser.add_argument("--only-summary", action="store_true", help="Skip live runs; summarize what is on disk")
    parser.add_argument(
        "--matrix",
        action="append",
        default=None,
        metavar="STATES:DIALOGS:RUNS",
        help=(
            "Expected rectangular block (comma lists), repeatable — e.g. "
            "'attachments,thread_file:code_raw,code_big:5'. Default: one block over "
            "--states x --dialogs x --runs."
        ),
    )
    parser.add_argument(
        "--rebuild-manifest",
        action="store_true",
        help="Re-issue manifest.json for an existing set; requires the same expected matrix (no self-certification)",
    )
    args = parser.parse_args(argv)

    if args.only_summary:
        try:
            manifest = verify_dataset(args.write_json_dir)
        except P7DatasetError as exc:
            print(f"refusing to summarize a broken dataset: {exc}", file=sys.stderr)
            return 2
        print(f"dataset manifest sha256={manifest_sha256(manifest)} files={manifest.get('file_count')}")
        runs = load_runs(args.write_json_dir)
        print(summary(runs))
        return 0

    try:
        expected = (
            expected_combos_for_groups(args.matrix)
            if args.matrix
            else expected_combos(states=args.states, dialogs=args.dialogs, runs=args.runs)
        )
    except P7DatasetError as exc:
        print(f"bad expected matrix: {exc}", file=sys.stderr)
        return 2

    if args.rebuild_manifest:
        try:
            manifest = build_manifest(args.write_json_dir, expected=expected)
        except P7DatasetError as exc:
            print(f"refusing to certify a broken dataset: {exc}", file=sys.stderr)
            return 2
        write_manifest(args.write_json_dir, manifest)
        print(f"manifest sha256={manifest_sha256(manifest)} files={manifest.get('file_count')}")
        print(f"turns={manifest.get('turn_count')} dialog_turns={manifest.get('dialog_turn_count')}")
        return 0

    if args.runs < 1:
        print("--runs must be >= 1", file=sys.stderr)
        return 2
    settings = _prepare_settings(args.env_file.resolve())
    staging = reset_staging(args.write_json_dir)
    try:
        for state_id in args.states:
            for dialog_id in args.dialogs:
                for run in range(1, args.runs + 1):
                    print(f"→ {state_id} / {dialog_id} run {run}/{args.runs}", file=sys.stderr)
                    result = asyncio.run(_run_one(settings=settings, state_id=state_id, dialog_id=dialog_id, run=run))
                    path = _write(result, staging)
                    for turn in result.turns:
                        print(
                            f"  t{turn.turn} kind={turn.task_kind or '-'} src={turn.answer_source or '-'} "
                            f"cont={turn.continuation_kind or '-'} fence={','.join(turn.fence_kinds) or '-'} "
                            f"review={turn.requires_review} leaks={','.join(turn.leaks) or '-'} "
                            f"chars={len(turn.answer_text)} :: {turn.answer_text[:110]!r}",
                            file=sys.stderr,
                        )
                    if result.error:
                        print(f"  harness_error={result.error}", file=sys.stderr)
                    print(f"  wrote {path}", file=sys.stderr)
        manifest = publish_dataset(staging, args.write_json_dir, expected=expected)
    except BaseException:
        # The live set was never touched; the staging copy is disposable evidence of the crash.
        print(f"run did not publish; live dataset untouched (staging kept at {staging})", file=sys.stderr)
        raise
    print(
        f"published {args.write_json_dir}: files={manifest.get('file_count')} "
        f"turns={manifest.get('turn_count')} manifest sha256={manifest_sha256(manifest)}"
    )

    if args.summary:
        print(summary(load_runs(args.write_json_dir)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
