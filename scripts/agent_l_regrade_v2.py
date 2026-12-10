"""Re-grade the saved L artifacts with the applied v2 check.

Kept as a *measurement* script: it prints v1 and v2 side by side for every artifact set
so the effect of the one changed check stays attributable. The production grading paths
(``grade_agent_l.py``, ``agent_l_compare.py``) already call v2; this script exists to
re-measure historical artifacts, not to decide anything.

    uv run python scripts/agent_l_regrade_v2.py
    uv run python scripts/agent_l_regrade_v2.py --json-out scratch_regrade_v2.json
"""

from __future__ import annotations

import argparse
import json
import sys

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from palatium_ai.application.agents.evals.agent_l import load_cases
from palatium_ai.application.agents.evals.agent_l.grader import failed_checks
from palatium_ai.application.agents.evals.agent_l.grader_v2 import (
    SearchReplay,
    failed_checks_v2,
    unverifiable_checks_v2,
)

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from agent_l_replay import build_replay  # noqa: E402
from grade_agent_l import collect_turns  # noqa: E402

#: Split → artifact directories. ``baseline_v1`` is the set the first baseline was
#: recorded from (pre-prompt-cut); ``step0`` is the post-cut set the v2 baseline uses.
SETS: dict[str, dict[str, tuple[str, ...]]] = {
    "baseline_v1_dev": {"dev": ("tests/fixtures/agent_p8/edms", "tests/fixtures/agent_p8/files")},
    "baseline_v1_test": {
        "test": (
            "tests/fixtures/agent_p8/test_no_file",
            "tests/fixtures/agent_p8/test_thread",
        )
    },
    "step0_dev": {"dev": ("tests/fixtures/agent_p8/step0/edms", "tests/fixtures/agent_p8/step0/files")},
    "step0_test": {"test": ("tests/fixtures/agent_p8/step0/test_post",)},
    "test2": {
        "test2": (
            "tests/fixtures/agent_p8/step0/test2_profile_valid",
            "tests/fixtures/agent_p8/step0/test2_profile_expired",
            "tests/fixtures/agent_p8/step0/test2_files",
            "tests/fixtures/agent_p8/step0/test2_code",
        )
    },
}


def _grade(cases: list[dict[str, Any]], dirs_by_split: Mapping[str, tuple[str, ...]], replay: Any) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for case in cases:
        split = str(case["split"])
        dirs = dirs_by_split.get(split)
        if dirs is None:
            continue
        specs = [str(spec) for spec in case.get("checks") or []]
        turns = collect_turns(case, dirs)
        v1_failed: list[list[str]] = []
        v2_failed: list[list[str]] = []
        unverifiable: list[list[str]] = []
        for turn in turns:
            v1_failed.append(failed_checks(turn, specs))
            v2_failed.append(failed_checks_v2(turn, specs, replay))
            unverifiable.append(unverifiable_checks_v2(turn, specs, replay))
        rows.append(
            {
                "id": str(case["id"]),
                "runs": len(turns),
                "v1": sum(1 for failures in v1_failed if not failures) / len(turns) if turns else 0.0,
                "v2": sum(1 for failures in v2_failed if not failures) / len(turns) if turns else 0.0,
                "v2_permissive": (
                    sum(
                        1
                        for failures, unknown in zip(v2_failed, unverifiable, strict=True)
                        if not [spec for spec in failures if spec not in unknown]
                    )
                    / len(turns)
                    if turns
                    else 0.0
                ),
                "v1_failing": sorted({spec for failures in v1_failed for spec in failures}),
                "v2_failing": sorted({spec for failures in v2_failed for spec in failures}),
                "unverifiable": sorted({spec for checks in unverifiable for spec in checks}),
            }
        )
    return {"rows": rows}


def _mean(rows: list[dict[str, Any]], key: str) -> float:
    return sum(float(row[key]) for row in rows) / len(rows) if rows else 0.0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)

    cases = load_cases(Path("tests/fixtures/agent_l/cases.jsonl"))
    cases += load_cases(Path("tests/fixtures/agent_l_test2/cases.jsonl"))
    replay: SearchReplay = build_replay()

    payload: dict[str, Any] = {"sets": {}}
    for set_name, dirs_by_split in SETS.items():
        graded = _grade(cases, dirs_by_split, replay)
        rows = graded["rows"]
        present = [row for row in rows if row["runs"]]
        if not present:
            print(f"{set_name:<16} no artifacts")
            continue
        print(
            f"{set_name:<16} v1 {_mean(present, 'v1'):.3f}  v2 {_mean(present, 'v2'):.3f}  "
            f"v2-permissive {_mean(present, 'v2_permissive'):.3f}  ({len(present)} cases)"
        )
        changed = [row for row in present if row["v1"] != row["v2"] or row["v2"] != row["v2_permissive"] or row["unverifiable"]]
        for row in changed:
            print(
                f"  {row['id']:<4} v1={row['v1']:.2f} v2={row['v2']:.2f} "
                f"v2-permissive={row['v2_permissive']:.2f} "
                f"v1-failing={','.join(row['v1_failing']) or '-'} "
                f"v2-failing={','.join(row['v2_failing']) or '-'} "
                f"unverifiable={','.join(row['unverifiable']) or '-'}"
            )
        payload["sets"][set_name] = {"rows": rows}

    if args.json_out is not None:
        args.json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
