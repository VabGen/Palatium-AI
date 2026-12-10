"""Re-measure the six S1 arms after step B, mechanically and without touching the product.

Step B changes how the answer source is resolved, so the six arms of
``docs/agent_s_bounded_experiment.md`` have to be re-run on the new code and compared with
the numbers frozen today. Doing that by hand invites the exact failure the S1 report is
about: numbers compared across two different trees. This script makes the comparison
mechanical:

1. **gate** — ``tests/contract`` must be green. The owner's rule is «no measurements while the
   contract is red», so this is a precondition, not a warning; there is no bypass flag.
2. **fingerprint** — the code state is hashed before and after the run (same script the
   report uses), and both are written next to the results.
3. **six arms** — baseline / bounded / bounded-exp on dev and on test, with the same case set
   (S1–S60), the same five runs per case and the same flags as the frozen run.
4. **compare** — every metric is diffed against ``docs/agent_s_bounded_experiment.metrics.json``
   and written as ``comparison.{json,md}``. The markdown is reviewable; the JSON is what a
   test or a later script can assert on.

``--plan`` prints exactly what would run and exits 0, so the wiring is testable without an
LLM call. ``--snapshot`` regenerates the frozen metrics file from the recorded artifacts
(this is how it was produced in the first place).

Usage::

    uv run python scripts/edms_after_b_remeasure.py --plan
    uv run python scripts/edms_after_b_remeasure.py --snapshot docs/agent_s_bounded_experiment.metrics.json
    uv run python scripts/edms_after_b_remeasure.py --before docs/agent_s_bounded_experiment.metrics.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys

from dataclasses import dataclass
from pathlib import Path
from typing import Final

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import code_state_fingerprint  # noqa: E402

_SCHEMA: Final = "agent-s-bounded-metrics/1"
_REPO: Final = Path(__file__).resolve().parents[1]
_ARTIFACTS: Final = _REPO / "artifacts" / "agent_s"
_RUNNER: Final = "scripts/run_agent_s_live.py"

#: The frozen run used five runs per case; a re-measure with a different count is not comparable.
RUNS_PER_CASE: Final = 5

#: Metrics compared arm by arm. Names are the keys the runner writes, so nothing is invented.
_COMPARED: Final = (
    "cases",
    "green",
    "green_share",
    "missing_tool_chain",
    "missing_cite",
    "total_calls",
    "extra_calls",
    "total_tokens",
    "tokens_per_turn",
    "turns",
    "invented_ids",
    "hitl_violations",
    "loop_turns",
)


#: Pairs whose difference isolates B: the control and the treated arm are measured on the same
#: tree, so a grader shift moves both and cancels in ``(treated Δ) - (control Δ)``.
_PAIRS: Final = (
    ("dev baseline", "dev bounded"),
    ("dev baseline", "dev bounded-exp"),
    ("test baseline", "test bounded"),
    ("test baseline", "test bounded-exp"),
)

#: Metrics whose difference-in-differences is worth reading; counts are exact, the rest rounded.
_DID_METRICS: Final = (
    "green",
    "missing_tool_chain",
    "missing_cite",
    "total_calls",
    "extra_calls",
    "total_tokens",
    "invented_ids",
    "hitl_violations",
)


@dataclass(frozen=True, slots=True)
class Arm:
    """One column of the report: an artifact, the summary key inside it, and the CLI flags."""

    name: str
    artifact: str
    summary_key: str
    flags: tuple[str, ...]
    out_dir: str

    @property
    def summary(self) -> Path:
        """One file per arm: the two baseline arms must not overwrite each other."""
        return _ARTIFACTS / "after_b" / f"{self.out_dir.replace('/', '_')}.json"

    @property
    def command(self) -> list[str]:
        return [
            "uv",
            "run",
            "python",
            _RUNNER,
            *self.flags,
            "--runs",
            str(RUNS_PER_CASE),
            "--out",
            f"artifacts/agent_s/{self.out_dir}",
            "--summary",
            self.summary.relative_to(_REPO).as_posix(),
        ]


ARMS: Final = (
    Arm("dev baseline", "baseline_x5.json", "dev", (), "after_b/dev_baseline"),
    Arm("dev bounded", "bounded_dev_x5.json", "dev", ("--bounded",), "after_b/dev_bounded"),
    Arm(
        "dev bounded-exp",
        "bounded_dev_exp_x5.json",
        "dev",
        ("--bounded", "--expand-loop-intents", "tool_execution"),
        "after_b/dev_bounded_exp",
    ),
    Arm("test baseline", "baseline_x5.json", "test_aggregate_only", ("--test-only",), "after_b/test_baseline"),
    Arm("test bounded", "bounded_test_x5.json", "test_aggregate_only", ("--bounded", "--test-only"), "after_b/test_bounded"),
    Arm(
        "test bounded-exp",
        "bounded_test_exp_x5.json",
        "test_aggregate_only",
        ("--bounded", "--expand-loop-intents", "tool_execution", "--test-only"),
        "after_b/test_bounded_exp",
    ),
)


def _sha256(path: Path) -> str:
    # Canonical content hash: CRLF and LF checkouts of the same file agree (owner item 3).
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _case_ids() -> dict[str, list[str]]:
    """The frozen case set, straight from the module the runner reads (inside ``domain``)."""
    from palatium_ai.domain.mcp.agent_s_eval import DEV_CASES, TEST_CASES

    return {"dev": sorted(case.case_id for case in DEV_CASES), "test": sorted(case.case_id for case in TEST_CASES)}


def _check_case_set(before: dict[str, object]) -> str | None:
    """A comparison across a different case set is meaningless: refuse it by name, not by silence."""
    expected = before.get("case_set")
    if not isinstance(expected, dict):
        return "--before has no 'case_set' section"
    actual = _case_ids()
    for half in ("dev", "test"):
        want, have = expected.get(half), actual[half]
        if want != have:
            missing = sorted(set(have) - set(want or []))
            extra = sorted(set(want or []) - set(have))
            return f"case set {half} changed (missing={missing[:5]}, added={extra[:5]})"
    return None


def _load_arm(arm: Arm) -> dict[str, object]:
    payload = json.loads((_ARTIFACTS / arm.artifact).read_text(encoding="utf-8"))
    summary = payload.get(arm.summary_key)
    if not isinstance(summary, dict):
        raise SystemExit(f"{arm.artifact}: no {arm.summary_key!r} section")
    return summary


def _metrics(summary: dict[str, object]) -> dict[str, object]:
    """Flatten one summary into the compared metrics, including the three stop reasons."""
    stops = summary.get("loop_stop_reasons")
    stop_map = stops if isinstance(stops, dict) else {}
    metrics: dict[str, object] = {key: summary.get(key, 0) for key in _COMPARED}
    metrics["stopped_goal"] = stop_map.get("goal_satisfied", 0)
    metrics["stopped_budget"] = stop_map.get("hop_budget", 0)
    metrics["stopped_needs_user"] = stop_map.get("needs_user", 0)
    return metrics


def snapshot(destination: Path) -> int:
    """Freeze today's six arms (from the recorded artifacts) into the machine-readable file."""
    arms: dict[str, dict[str, object]] = {}
    sources: dict[str, dict[str, object]] = {}
    for arm in ARMS:
        path = _ARTIFACTS / arm.artifact
        if not path.is_file():
            print(f"missing artifact {path}", file=sys.stderr)
            return 2
        arms[arm.name] = _metrics(_load_arm(arm))
        sources[arm.name] = {"artifact": f"artifacts/agent_s/{arm.artifact}", "sha256": _sha256(path)}
    payload = {
        "schema": _SCHEMA,
        "note": "Frozen S1 numbers. Regenerate only together with docs/agent_s_bounded_experiment.md.",
        "case_set": _case_ids(),
        "arms": arms,
        "sources": sources,
    }
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {destination}")
    for name, values in arms.items():
        print(f"  {name:<18} green={values['green']}/{values['cases']} calls={values['total_calls']}")
    return 0


_GRADER: Final = _REPO / "src" / "palatium_ai" / "domain" / "mcp" / "agent_s_eval.py"

#: The oldest number-bearing artifact: anything edited after it can move the comparison.
_REFERENCE_ARTIFACT: Final = _ARTIFACTS / "baseline_x5.json"


def _grader_drift() -> str | None:
    """``green`` / ``missing_*`` are the grader's verdict, so a grader edit is a confounder.

    The metrics cannot tell "B helped" from "the grader changed its mind"; say so instead of
    presenting the diff as B's effect.
    """
    if not _GRADER.is_file() or not _REFERENCE_ARTIFACT.is_file():
        return None
    if _GRADER.stat().st_mtime <= _REFERENCE_ARTIFACT.stat().st_mtime:
        return None
    try:
        label = _GRADER.relative_to(_REPO).as_posix()
    except ValueError:  # a test double outside the repo
        label = _GRADER.name
    return f"{label} изменён позже эталонного артефакта — Δ смешан с правкой грейдера, а не только с шагом B"


def _uv() -> str:
    """Absolute path to ``uv``: a partial path in a subprocess is a linter error for a reason."""
    found = shutil.which("uv")
    if found is None:
        raise SystemExit("uv is not on PATH — run the gate manually and fix the environment")
    return found


def _contract_gate() -> tuple[bool, str]:
    """The owner's precondition: no measurements while ``tests/contract`` is red."""
    print("gate: uv run pytest tests/contract -q", file=sys.stderr)
    completed = subprocess.run(  # noqa: S603 - fixed argv, resolved executable
        [_uv(), "run", "pytest", "tests/contract", "-q"],
        cwd=_REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    tail = "\n".join(line for line in completed.stdout.splitlines()[-3:] if line.strip())
    return completed.returncode == 0, tail


def _plan() -> None:
    print("preconditions:")
    print("  1. tests/contract must be green (gate aborts otherwise)")
    print("  2. case_set from --before must equal agent_s_eval (gate aborts otherwise)")
    print("  3. code fingerprint captured before and after the run")
    print("commands:")
    print("  uv run python scripts/code_state_fingerprint.py --files --json artifacts/agent_s/code_state_after_b.json")
    for arm in ARMS:
        print("  " + " ".join(arm.command))
    print("  uv run python scripts/code_state_fingerprint.py --files --json artifacts/agent_s/code_state_after_b_done.json")


def _difference_in_differences(rows: dict[str, dict[str, object]]) -> dict[str, dict[str, object]]:
    """``(treated_after - treated_before) - (control_after - control_before)``.

    Why this and not "new numbers vs §2": the grader changed after the frozen run, so a raw
    before/after delta mixes B with the grader. Inside one run both arms share the grader, and
    the difference of their deltas keeps only what the flag (i.e. B) changed.
    """
    did: dict[str, dict[str, object]] = {}
    for control, treated in _PAIRS:
        control_row = rows.get(control)
        treated_row = rows.get(treated)
        if not isinstance(control_row, dict) or not isinstance(treated_row, dict):
            continue
        entry: dict[str, object] = {}
        for metric in _DID_METRICS:
            control_pair = control_row.get(metric)
            treated_pair = treated_row.get(metric)
            if not isinstance(control_pair, dict) or not isinstance(treated_pair, dict):
                continue
            try:
                control_delta = int(control_pair["after"]) - int(control_pair["before"])
                treated_delta = int(treated_pair["after"]) - int(treated_pair["before"])
            except KeyError, TypeError, ValueError:
                continue
            entry[metric] = treated_delta - control_delta
        did[f"{treated} - {control}"] = entry
    return did


def _compare(before: dict[str, object], after: dict[str, dict[str, object]]) -> dict[str, object]:
    arms = before.get("arms")
    if not isinstance(arms, dict):
        raise SystemExit("--before has no 'arms' section")
    rows: dict[str, dict[str, object]] = {}
    for arm, values in after.items():
        reference = arms.get(arm)
        if not isinstance(reference, dict):
            raise SystemExit(f"--before has no arm {arm!r}")
        rows[arm] = {
            key: {"before": reference.get(key, 0), "after": values.get(key, 0)}
            for key in (*_COMPARED, "stopped_goal", "stopped_budget", "stopped_needs_user")
        }
    return {"schema": _SCHEMA, "arms": rows, "did": _difference_in_differences(rows)}


def _render_markdown(comparison: dict[str, object], fingerprint: dict[str, str]) -> str:
    arms = comparison["arms"]
    if not isinstance(arms, dict):
        raise SystemExit("comparison has no arms")
    lines = [
        "# S1 после шага B: до/после",
        "",
        "Сгенерировано `scripts/edms_after_b_remeasure.py`; руками не править.",
        "",
        f"- отпечаток кода до прогона: `{fingerprint.get('before', '—')}`",
        f"- отпечаток кода после прогона: `{fingerprint.get('after', '—')}`",
        "",
        "| Плечо | метрика | до B | после B | Δ |",
        "|---|---|---|---|---|",
    ]
    for arm, metrics in arms.items():
        if not isinstance(metrics, dict):
            continue
        for key, pair in metrics.items():
            if not isinstance(pair, dict):
                continue
            before, after = pair.get("before"), pair.get("after")
            delta = f"{after - before:+}" if isinstance(before, int) and isinstance(after, int) else "—"
            lines.append(f"| {arm} | `{key}` | {before} | {after} | {delta} |")
    lines.append("")
    lines.append("## Изолированный эффект B")
    lines.append("")
    lines.append("ΔΔ = (плечо после - плечо до) - (контроль после - контроль до). Обе половины пары")
    lines.append("сняты на одном коде, поэтому сдвиг грейдера гасится, остаётся вклад флага.")
    lines.append("")
    lines.append("| Пара | метрика | ΔΔ |")
    lines.append("|---|---|---|")
    did = comparison.get("did")
    if isinstance(did, dict):
        for pair, metrics in did.items():
            if not isinstance(metrics, dict):
                continue
            for key, value in metrics.items():
                lines.append(f"| {pair} | `{key}` | {value:+} |")
    lines.append("")
    lines.append("Читать так: `green` и `missing_*` — главное; рост `total_calls` без роста `green` — цена без пользы.")
    return "\n".join(lines) + "\n"


def remeasure(before_path: Path, out_dir: Path) -> int:
    before_payload = json.loads(before_path.read_text(encoding="utf-8"))

    ok, tail = _contract_gate()
    if not ok:
        print("ABORT: tests/contract is red — measurements are forbidden until it is green", file=sys.stderr)
        print(tail, file=sys.stderr)
        return 2
    print("gate: contract green", file=sys.stderr)

    case_error = _check_case_set(before_payload)
    if case_error is not None:
        print(f"ABORT: {case_error} — набор кейсов другой, сравнение недействительно", file=sys.stderr)
        return 3
    print(f"gate: case set unchanged ({sum(len(v) for v in _case_ids().values())} cases)", file=sys.stderr)

    grader_warning = _grader_drift()
    if grader_warning is not None:
        print(f"WARN: {grader_warning}", file=sys.stderr)

    fingerprint_before = code_state_fingerprint.fingerprint(_REPO, with_files=False)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "code_state_before.json").write_text(
        json.dumps(fingerprint_before, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    after: dict[str, dict[str, object]] = {}
    for arm in ARMS:
        summary = arm.summary
        summary.parent.mkdir(parents=True, exist_ok=True)
        print(f"→ {arm.name}: {' '.join(arm.command)}", file=sys.stderr)
        completed = subprocess.run(arm.command, cwd=_REPO, check=False)  # noqa: S603 - fixed argv, no shell
        if completed.returncode != 0:
            print(f"ABORT: {arm.name} exited {completed.returncode}", file=sys.stderr)
            return completed.returncode
        after[arm.name] = _metrics(_load_arm_after(summary, arm))

    fingerprint_after = code_state_fingerprint.fingerprint(_REPO, with_files=False)
    (out_dir / "code_state_after.json").write_text(
        json.dumps(fingerprint_after, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    combined = {
        "before": str(fingerprint_before["combined_sha256"]),
        "after": str(fingerprint_after["combined_sha256"]),
    }
    if combined["before"] != combined["after"]:
        print("WARN: код изменился во время прогона — сравнение недействительно", file=sys.stderr)

    comparison = _compare(before_payload, after)
    payload = {**comparison, "code_state": combined, "grader_warning": grader_warning}
    (out_dir / "comparison.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out_dir / "comparison.md").write_text(_render_markdown(comparison, combined), encoding="utf-8")
    print(f"wrote {out_dir / 'comparison.md'}")
    return 0


def _load_arm_after(summary: Path, arm: Arm) -> dict[str, object]:
    payload = json.loads(summary.read_text(encoding="utf-8"))
    section = payload.get(arm.summary_key)
    if not isinstance(section, dict):
        raise SystemExit(f"{summary}: no {arm.summary_key!r} section")
    return section


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--plan", action="store_true", help="Print the gate and the six commands, run nothing")
    parser.add_argument("--snapshot", type=Path, default=None, help="Freeze today's artifacts into a metrics file")
    parser.add_argument("--before", type=Path, default=None, help="Frozen metrics to compare against")
    parser.add_argument("--out", type=Path, default=_ARTIFACTS / "after_b")
    args = parser.parse_args(argv)

    if args.plan:
        _plan()
        return 0
    if args.snapshot is not None:
        return snapshot(args.snapshot)
    if args.before is None:
        parser.error("either --plan, --snapshot or --before is required")
    return remeasure(args.before, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
