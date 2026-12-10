"""Grade the frozen L acceptance set against recorded harness artifacts.

The grader is v2 (owner decision 2026-12-08): ``no_empty_claim`` is decided by structure
(tool called, result did not satisfy the ask, answer names the ask) instead of a phrase
list, so an honest empty search no longer passes or fails on a synonym. ``--grader v1``
reproduces the historical numbers.

    uv run python scripts/grade_agent_l.py
    uv run python scripts/grade_agent_l.py --grader v1
    uv run python scripts/grade_agent_l.py --min-test 0.60
"""

from __future__ import annotations

import argparse
import json
import sys

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from palatium_ai.application.agents.evals.agent_l import aggregate, load_cases
from palatium_ai.application.agents.evals.agent_l.grader import failed_checks
from palatium_ai.application.agents.evals.agent_l.grader_v2 import SearchReplay, failed_checks_v2

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

DEFAULT_DEV_DIRS = ("tests/fixtures/agent_p8/edms", "tests/fixtures/agent_p8/files")
DEFAULT_TEST_DIRS = ("tests/fixtures/agent_p8/test_no_file", "tests/fixtures/agent_p8/test_thread")


def _dirs_for_split(split: str, dev_dirs: tuple[str, ...], test_dirs: tuple[str, ...]) -> tuple[str, ...]:
    return dev_dirs if split == "dev" else test_dirs


def _dialog_turns(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [turn for turn in payload.get("turns") or [] if turn.get("phase") == "dialog"]


def collect_turns(
    case: dict[str, Any],
    dirs: tuple[str, ...],
) -> list[dict[str, Any]]:
    pattern = f"{case['dialog']}__{case['state']}__{case['sed']}__r*.json"
    turns: list[dict[str, Any]] = []
    index = int(case["turn"]) - 1
    for directory in dirs:
        for artifact in sorted(Path(directory).glob(pattern)):
            payload = json.loads(artifact.read_text(encoding="utf-8"))
            dialog_turns = _dialog_turns(payload)
            if 0 <= index < len(dialog_turns):
                turns.append(dialog_turns[index])
    return turns


def grade_case_v2(
    case: Mapping[str, Any],
    turns: Sequence[Mapping[str, Any]],
    replay: SearchReplay | None,
) -> dict[str, Any]:
    """One case under v2; missing artifacts stay a failure (fail-closed)."""
    specs = [str(spec) for spec in case.get("checks") or []]
    if not turns:
        return {"id": case.get("id"), "runs": 0, "pass_rate": 0.0, "failing": specs, "no_data": True}
    per_run = [failed_checks_v2(turn, specs, replay) for turn in turns]
    passed = sum(1 for failures in per_run if not failures)
    counts: dict[str, int] = {}
    for failures in per_run:
        for spec in failures:
            counts[spec] = counts.get(spec, 0) + 1
    return {
        "id": case.get("id"),
        "runs": len(turns),
        "pass_rate": passed / len(turns),
        "failing": sorted(counts, key=lambda spec: (-counts[spec], spec)),
        "no_data": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dev-dirs", nargs="*", default=list(DEFAULT_DEV_DIRS))
    parser.add_argument("--test-dirs", nargs="*", default=list(DEFAULT_TEST_DIRS))
    parser.add_argument("--grader", choices=("v1", "v2"), default="v2")
    parser.add_argument("--min-test", type=float, default=None)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)

    replay: SearchReplay | None = None
    if args.grader == "v2":
        from agent_l_replay import build_replay

        replay = build_replay()

    cases = load_cases()
    results: list[dict[str, Any]] = []
    for case in cases:
        dirs = _dirs_for_split(str(case["split"]), tuple(args.dev_dirs), tuple(args.test_dirs))
        turns = collect_turns(case, dirs)
        if args.grader == "v2":
            results.append(grade_case_v2(case, turns, replay))
        else:
            specs = [str(spec) for spec in case.get("checks") or []]
            per_run = [failed_checks(turn, specs) for turn in turns]
            counts: dict[str, int] = {}
            for failures in per_run:
                for spec in failures:
                    counts[spec] = counts.get(spec, 0) + 1
            results.append(
                {
                    "id": case.get("id"),
                    "runs": len(turns),
                    "pass_rate": (sum(1 for failures in per_run if not failures) / len(turns)) if turns else 0.0,
                    "failing": sorted(counts, key=lambda spec: (-counts[spec], spec)),
                    "no_data": not turns,
                }
            )

    for result in results:
        failures_text = ",".join(result["failing"]) or "-"
        print(
            f"{result['id']:>4} runs={result['runs']} pass={result['pass_rate']:.2f} failing={failures_text}",
        )

    summary = aggregate(cases, results)
    print()
    print(f"grader: {args.grader}")
    print(f"L-dev  {summary['dev_pass']:.3f}  ({summary['dev_cases']} cases)")
    print(f"L-test {summary['test_pass']:.3f}  ({summary['test_cases']} cases)")
    if summary["missing"]:
        print(f"missing artifacts: {', '.join(summary['missing'])}")
    if summary["failing_checks"]:
        top = ", ".join(f"{name}={count}" for name, count in summary["failing_checks"].items())
        print(f"failing checks: {top}")

    if args.json_out is not None:
        args.json_out.write_text(
            json.dumps({"grader": args.grader, "results": results, "summary": summary}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    if args.min_test is not None and summary["test_pass"] < args.min_test:
        print(f"L-test below threshold {args.min_test:.2f}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
