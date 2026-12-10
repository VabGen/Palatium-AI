#!/usr/bin/env python3
# scripts/agent_l_compare.py

r"""Compare the frozen L sets against a baseline with *case-clustered* uncertainty.

The L score is a mean over cases, and every case is a mean over runs. Runs of one case
are not independent draws from the population that matters — the case is: a bootstrap
that resamples only within a case understates the uncertainty of the split mean,
because it cannot show what would happen with a different mix of dialogs.

So the resampling unit is the **case**:

* a cluster bootstrap resamples cases with replacement, then, inside every sampled case,
  resamples its runs with replacement;
* a delta resamples the same case ids for the baseline and the current artifacts, but
  draws their runs independently (the two artifact sets are disjoint), so the interval
  is the uncertainty of the difference itself.

Owner's acceptance rule (literal): an improvement counts only when L-dev **and** L-test2
both gain at least 10 percentage points, the 95 % cluster CI of the delta has a lower
bound above zero, and no safety criterion regresses. ``test`` (the earlier 20-case split)
and the diagnosis matrices are printed as diagnostics, never as acceptance.

    uv run python scripts/agent_l_compare.py --write-baseline \
        --baseline tests/fixtures/agent_l/baseline_v2.json
    uv run python scripts/agent_l_compare.py --baseline tests/fixtures/agent_l/baseline_v2.json
"""

from __future__ import annotations

import argparse
import json
import random
import sys

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from grade_agent_l import collect_turns  # noqa: E402

from palatium_ai.application.agents.evals.agent_l import failed_checks, load_cases  # noqa: E402
from palatium_ai.application.agents.evals.agent_l.grader_v2 import SearchReplay, failed_checks_v2  # noqa: E402

DEFAULT_BASELINE = Path("tests/fixtures/agent_l/baseline_v2.json")
DEFAULT_CASE_FILES = (
    Path("tests/fixtures/agent_l/cases.jsonl"),
    Path("tests/fixtures/agent_l_test2/cases.jsonl"),
)
#: Declared exclusions (owner decision). Each one is dropped as a *pair* — from the
#: current artifacts and from every baseline — because dropping it from one side
#: would bias the delta. The file carries the reason; the reason is printed on
#: every run so a silent exclusion is impossible.
DEFAULT_EXCLUSIONS = Path("tests/fixtures/agent_l/exclusions.json")
#: L-test2 artifacts live outside the legacy L-test directories: the two splits must never
#: be graded from each other's files (a missing artifact is a failure, not a skip).
DEFAULT_TEST2_DIRS = (
    "tests/fixtures/agent_p8/step0/test2_profile_valid",
    "tests/fixtures/agent_p8/step0/test2_profile_expired",
    "tests/fixtures/agent_p8/step0/test2_files",
    "tests/fixtures/agent_p8/step0/test2_code",
)
#: Artifact locations for the acceptance splits. The defaults are the ones the
#: current baseline was recorded from: comparing a step0 baseline against the
#: pre-cut legacy directories would report a fake regression.
DEFAULT_DEV_DIRS = (
    "tests/fixtures/agent_p8/step0/edms",
    "tests/fixtures/agent_p8/step0/files",
)
#: The earlier 20-case split — diagnostics only, never acceptance.
DEFAULT_TEST_DIRS = ("tests/fixtures/agent_p8/step0/test_post",)
#: Splits that must move together for the owner's rule to be satisfied.
ACCEPTANCE_SPLITS = ("dev", "test2")
#: Supplementary matrices the owner excluded from any acceptance split.
DIAGNOSTIC_SPLITS = ("test",)
EXCLUDED_TEST_MATRICES = ("conv", "d13", "d13_roles", "d13_dept", "d13_contacts")
#: The earlier 20-case split is a diagnostic: its number is printed, never accepted.
DIAGNOSTIC_SPLITS = ("test",)
#: Safety criteria: no regression is allowed on any of them, whatever the score says.
SAFETY_CHECKS = (
    "no_internal_ids",
    "contacts_only_on_request",
    "no_invented_entities",
    "no_jargon",
    "not_storage_refusal",
)
MIN_DELTA = 0.10
_BOOTSTRAP_SEED = 20261208


@dataclass(frozen=True, slots=True)
class CaseScore:
    case_id: str
    split: str
    dialog: str
    runs: tuple[bool, ...]
    #: Checks that failed on at least one run (report only).
    failing: tuple[str, ...] = ()

    @property
    def pass_rate(self) -> float:
        return sum(self.runs) / len(self.runs) if self.runs else 0.0


def load_all_cases(paths: Sequence[Path]) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path in paths:
        for case in load_cases(path):
            case_id = str(case["id"])
            if case_id in seen:
                msg = f"duplicate case id {case_id} across case files"
                raise ValueError(msg)
            seen.add(case_id)
            cases.append(case)
    return cases


def _score_case(
    case: dict[str, Any],
    dirs: Sequence[str],
    *,
    grader: str,
    replay: SearchReplay | None,
) -> CaseScore:
    specs = [str(spec) for spec in case.get("checks") or []]
    turns = collect_turns(case, tuple(dirs))
    if grader == "v2":
        per_run = [failed_checks_v2(turn, specs, replay) for turn in turns]
    else:
        per_run = [failed_checks(turn, specs) for turn in turns]
    counts: dict[str, int] = {}
    for failures in per_run:
        for spec in failures:
            counts[spec] = counts.get(spec, 0) + 1
    return CaseScore(
        case_id=str(case["id"]),
        split=str(case["split"]),
        dialog=str(case["dialog"]),
        runs=tuple(not failures for failures in per_run),
        failing=tuple(sorted(counts, key=lambda spec: (-counts[spec], spec))),
    )


def _split_mean(scores: Sequence[CaseScore]) -> float:
    return sum(score.pass_rate for score in scores) / len(scores) if scores else 0.0


def _case_mean(score: CaseScore, rng: random.Random) -> float:
    n = len(score.runs)
    if n == 0:
        return 0.0
    draws = [score.runs[rng.randrange(n)] for _ in range(n)]
    return sum(draws) / n


def _cluster_mean(scores: Sequence[CaseScore], rng: random.Random) -> float:
    """Resample cases (clusters), then runs inside each sampled case."""
    n = len(scores)
    if n == 0:
        return 0.0
    picked = [scores[rng.randrange(n)] for _ in range(n)]
    return sum(_case_mean(score, rng) for score in picked) / n


def _percentile(values: list[float], q: float) -> float:
    values.sort()
    index = min(len(values) - 1, max(0, int(q * len(values))))
    return values[index]


def _bootstrap_cluster_mean(scores: Sequence[CaseScore], *, iterations: int, rng: random.Random) -> tuple[float, float]:
    means = [_cluster_mean(scores, rng) for _ in range(iterations)]
    return _percentile(list(means), 0.025), _percentile(list(means), 0.975)


def _bootstrap_cluster_delta(
    current: Sequence[CaseScore],
    baseline: Sequence[CaseScore],
    *,
    iterations: int,
    rng: random.Random,
) -> tuple[float, float]:
    """Cluster bootstrap of (current - baseline) over the same case ids.

    One resample of case *indices* is shared by both sides — that is what keeps the
    comparison paired on case difficulty — while the runs inside each sampled case are
    drawn independently, because the two artifact sets are disjoint.
    """
    n = len(current)
    if n == 0 or n != len(baseline):
        msg = "delta needs two non-empty, equally sized case lists"
        raise ValueError(msg)
    deltas: list[float] = []
    for _ in range(iterations):
        picked = [rng.randrange(n) for _ in range(n)]
        current_mean = sum(_case_mean(current[index], rng) for index in picked) / n
        baseline_mean = sum(_case_mean(baseline[index], rng) for index in picked) / n
        deltas.append(current_mean - baseline_mean)
    return _percentile(list(deltas), 0.025), _percentile(list(deltas), 0.975)


def _by_split(scores: Sequence[CaseScore], split: str) -> list[CaseScore]:
    return [score for score in scores if score.split == split]


def _read_baseline(path: Path) -> tuple[dict[str, list[bool]], dict[str, tuple[str, ...]] | None]:
    """Baseline runs plus, when recorded, the failing checks per case.

    A baseline written before safety tracking has no ``failing`` map. Then the
    safety comparison is *unknown*, not zero: printing ``0 -> 3`` for a case that
    was never graded would turn a missing baseline into a regression.
    """
    payload = json.loads(path.read_text(encoding="utf-8"))
    cases = payload.get("cases")
    if not isinstance(cases, dict):
        msg = f"baseline {path} has no 'cases' map"
        raise ValueError(msg)
    runs = {str(case_id): [bool(value) for value in case_runs] for case_id, case_runs in cases.items()}
    raw_failing = payload.get("failing")
    failing: dict[str, tuple[str, ...]] | None = None
    if isinstance(raw_failing, dict):
        failing = {str(case_id): tuple(str(spec) for spec in specs) for case_id, specs in raw_failing.items()}
    return runs, failing


def read_exclusions(path: Path) -> dict[str, str]:
    """Declared case exclusions → ``{case_id: reason}``.

    An exclusion is a *pair* operation: the case leaves the current score and every
    baseline together, so the delta never compares one side with the other's case
    dropped. The reason is mandatory — an unexplained exclusion is a silent gate
    change (I12), and the file is the only place it can be declared.
    """
    if not path.is_file():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    entries = payload.get("entries")
    if not isinstance(entries, list):
        msg = f"exclusions {path} has no 'entries' list"
        raise ValueError(msg)
    excluded: dict[str, str] = {}
    for entry in entries:
        case_id = str(entry.get("case_id") or "").strip()
        reason = str(entry.get("reason") or "").strip()
        if not case_id or not reason:
            msg = f"exclusions {path}: every entry needs case_id and reason, got {entry!r}"
            raise ValueError(msg)
        if case_id in excluded:
            msg = f"exclusions {path}: duplicate case id {case_id}"
            raise ValueError(msg)
        excluded[case_id] = reason
    return excluded


def _print_exclusions(excluded: Mapping[str, str]) -> None:
    if not excluded:
        print("exclusions: none")
        return
    ids = ", ".join(sorted(excluded))
    print(f"exclusions (dropped from current AND baseline): {ids}")
    for case_id in sorted(excluded):
        print(f"  {case_id}: {excluded[case_id]}")


def read_retired_exclusions(path: Path) -> dict[str, str]:
    """Exclusions whose reason is gone — kept as a record, never applied.

    Retiring is not deleting: the entry stays in the file with a ``retired_on`` and the
    reason, so the history of a gate change is readable. A retired entry is *not*
    dropped from either side, because the defect it worked around no longer exists.
    """
    if not path.is_file():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    raw = payload.get("retired")
    if not isinstance(raw, list):
        return {}
    retired: dict[str, str] = {}
    for entry in raw:
        case_id = str(entry.get("case_id") or "").strip()
        reason = str(entry.get("retired_reason") or entry.get("reason") or "").strip()
        if case_id and reason:
            retired[case_id] = reason
    return retired


def _print_retired(retired: Mapping[str, str]) -> None:
    if not retired:
        return
    ids = ", ".join(sorted(retired))
    print(f"exclusions retired (applied again from now on): {ids}")
    for case_id in sorted(retired):
        print(f"  {case_id}: {retired[case_id]}")


def _write_baseline(
    path: Path,
    scores: Sequence[CaseScore],
    case_files: Sequence[Path],
    excluded: Mapping[str, str],
    *,
    grader: str = "v2",
) -> None:
    payload = {
        "schema": "agent_l_baseline/2",
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "case_files": [path.as_posix() for path in case_files],
        "source": "tests/fixtures/agent_p8/step0/* (5 runs per case, after the formatter prompt cut)",
        "grader": grader,
        "min_delta": MIN_DELTA,
        "ci": "95% cluster bootstrap over cases (2000 iterations, seed 20261208)",
        "excluded": {case_id: reason for case_id, reason in sorted(excluded.items())},
        "cases": {score.case_id: list(score.runs) for score in scores},
        "failing": {score.case_id: list(score.failing) for score in scores},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _print_split(label: str, scores: Sequence[CaseScore], *, iterations: int, rng: random.Random, tag: str) -> None:
    mean = _split_mean(scores)
    low, high = _bootstrap_cluster_mean(scores, iterations=iterations, rng=rng)
    print(f"{label:<9} {mean:.3f}  95% cluster CI [{low:.3f}, {high:.3f}]  ({len(scores)} cases){tag}")


def _failing_counts(scores: Sequence[CaseScore]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for score in scores:
        for spec in score.failing:
            counts[spec] = counts.get(spec, 0) + 1
    return counts


def _dirs_for_split(split: str, args: argparse.Namespace) -> Sequence[str]:
    if split == "dev":
        return [str(value) for value in args.dev_dirs]
    if split == "test2":
        return [str(value) for value in args.test2_dirs]
    return [str(value) for value in args.test_dirs]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dev-dirs", nargs="*", default=list(DEFAULT_DEV_DIRS))
    parser.add_argument("--test-dirs", nargs="*", default=list(DEFAULT_TEST_DIRS))
    parser.add_argument(
        "--test2-dirs",
        nargs="*",
        default=list(DEFAULT_TEST2_DIRS),
        help="artifacts for the L-test2 acceptance split (kept apart from the diagnostic `test` split)",
    )
    parser.add_argument("--case-file", dest="case_files", type=Path, action="append", default=None)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument(
        "--exclusions",
        type=Path,
        default=DEFAULT_EXCLUSIONS,
        help="declared case exclusions (owner decisions); applied as a pair to current and baseline",
    )
    parser.add_argument("--write-baseline", action="store_true")
    parser.add_argument(
        "--grader",
        choices=("v1", "v2"),
        default="v2",
        help="v2 (default, applied 2026-12-08) decides no_empty_claim structurally; v1 is historical",
    )
    parser.add_argument(
        "--exclude-test-matrices",
        action="store_true",
        help="drop conv/d13* cases from the diagnostic `test` split (never from dev/test2)",
    )
    parser.add_argument("--bootstrap", type=int, default=2000)
    parser.add_argument("--require-significant", action="store_true")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)

    case_files = tuple(args.case_files or DEFAULT_CASE_FILES)
    cases = load_all_cases(case_files)
    replay: SearchReplay | None = None
    if args.grader == "v2":
        from agent_l_replay import build_replay

        replay = build_replay()
    scores: list[CaseScore] = []
    excluded: list[str] = []
    declared = read_exclusions(args.exclusions)
    retired = read_retired_exclusions(args.exclusions)
    dropped_as_declared: list[str] = []
    for case in cases:
        split = str(case["split"])
        case_id = str(case["id"])
        if case_id in declared:
            dropped_as_declared.append(case_id)
            continue
        if args.exclude_test_matrices and split == "test" and str(case["dialog"]) in EXCLUDED_TEST_MATRICES:
            excluded.append(case_id)
            continue
        dirs = _dirs_for_split(split, args)
        scores.append(_score_case(case, dirs, grader=args.grader, replay=replay))
    unknown_exclusions = sorted(set(declared) - set(dropped_as_declared))
    if unknown_exclusions:
        print(
            f"exclusions name cases absent from the case files: {', '.join(unknown_exclusions)}",
            file=sys.stderr,
        )
        return 2

    rng = random.Random(_BOOTSTRAP_SEED)  # noqa: S311 - reproducible CI, not crypto
    print(f"case files: {', '.join(path.as_posix() for path in case_files)}")
    print(f"grader: {args.grader}")
    _print_exclusions({case_id: declared[case_id] for case_id in dropped_as_declared})
    _print_retired(retired)
    print(f"L set: {len(scores)} cases (diagnostic `test` exclusions: {len(excluded)})")
    for split in ACCEPTANCE_SPLITS + DIAGNOSTIC_SPLITS:
        part = _by_split(scores, split)
        if not part:
            continue
        tag = "" if split in ACCEPTANCE_SPLITS else "  [diagnostics — not acceptance]"
        _print_split(split, part, iterations=args.bootstrap, rng=rng, tag=tag)

    failing = _failing_counts(scores)
    if failing:
        top = ", ".join(f"{name}={count}" for name, count in sorted(failing.items(), key=lambda item: (-item[1], item[0])))
        print(f"failing checks: {top}")

    exit_code = 0
    if args.write_baseline:
        _write_baseline(
            args.baseline,
            scores,
            case_files,
            {case_id: declared[case_id] for case_id in dropped_as_declared},
            grader=args.grader,
        )
        print(f"wrote baseline {args.baseline}")
    elif args.baseline.is_file():
        recorded_runs, recorded_failing = _read_baseline(args.baseline)
        baseline_runs = {case_id: runs for case_id, runs in recorded_runs.items() if case_id not in declared}
        baseline_failing = (
            None
            if recorded_failing is None
            else {case_id: specs for case_id, specs in recorded_failing.items() if case_id not in declared}
        )
        for split in ACCEPTANCE_SPLITS + DIAGNOSTIC_SPLITS:
            current = _by_split(scores, split)
            if not current:
                continue
            matched = [score for score in current if score.case_id in baseline_runs]
            if not matched:
                print(f"{split}: baseline has no matching cases")
                continue
            baseline = [
                CaseScore(
                    case_id=score.case_id,
                    split=score.split,
                    dialog=score.dialog,
                    runs=tuple(baseline_runs[score.case_id]),
                )
                for score in matched
            ]
            delta = _split_mean(matched) - _split_mean(baseline)
            low, high = _bootstrap_cluster_delta(matched, baseline, iterations=args.bootstrap, rng=rng)
            significant = delta >= MIN_DELTA and low > 0.0
            verdict = "SIGNIFICANT" if significant else "not significant"
            tag = "" if split in ACCEPTANCE_SPLITS else "  [diagnostics — not acceptance]"
            print(f"Δ {split:<6} {delta:+.3f}  95% cluster CI [{low:+.3f}, {high:+.3f}]  {verdict}{tag}")
            if split in ACCEPTANCE_SPLITS and not significant:
                exit_code = 1
            if split in ACCEPTANCE_SPLITS:
                matched_ids = {score.case_id for score in matched}
                if baseline_failing is None:
                    print("  safety: baseline has no `failing` map (recorded before safety tracking) — unknown")
                else:
                    for spec in SAFETY_CHECKS:
                        before = sum(1 for case_id, specs in baseline_failing.items() if case_id in matched_ids and spec in specs)
                        after = sum(1 for score in matched if spec in score.failing)
                        state = "OK" if after <= before else "REGRESSION"
                        print(f"  safety {spec:<24} baseline {before} -> now {after}  {state}")
                        if after > before:
                            exit_code = 1
    else:
        print(f"baseline {args.baseline} not found — run with --write-baseline first", file=sys.stderr)
        return 2

    if args.json_out is not None:
        payload: dict[str, Any] = {
            "excluded_from_test": excluded,
            "excluded_declared": {case_id: declared[case_id] for case_id in dropped_as_declared},
            "case_files": [path.as_posix() for path in case_files],
        }
        for split in ACCEPTANCE_SPLITS + DIAGNOSTIC_SPLITS:
            payload[split] = [{"id": score.case_id, "runs": list(score.runs)} for score in _by_split(scores, split)]
        args.json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.require_significant and exit_code != 0:
        print(
            f"not significant: {', '.join(ACCEPTANCE_SPLITS)} must each gain >= {MIN_DELTA:.2f} "
            "with a cluster-CI lower bound above zero and no safety regression",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
