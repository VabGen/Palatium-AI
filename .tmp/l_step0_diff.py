"""Per-case before/after for the formatter prompt cut (step 0 report)."""

from __future__ import annotations

import json
import sys

from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(_SCRIPTS))

from agent_l_compare import _score_case, load_all_cases  # noqa: E402

DEV = ("tests/fixtures/agent_p8/step0/edms", "tests/fixtures/agent_p8/step0/files")
TEST2 = (
    "tests/fixtures/agent_p8/step0/test2_profile_valid",
    "tests/fixtures/agent_p8/step0/test2_profile_expired",
    "tests/fixtures/agent_p8/step0/test2_files",
    "tests/fixtures/agent_p8/step0/test2_code",
)


def main() -> int:
    cases = load_all_cases(
        (
            Path("tests/fixtures/agent_l/cases.jsonl"),
            Path("tests/fixtures/agent_l_test2/cases.jsonl"),
        )
    )
    v1 = json.loads(Path("tests/fixtures/agent_l/baseline_v1.json").read_text(encoding="utf-8"))["cases"]
    print(f"{'case':<6}{'split':<7}{'dialog':<18}{'before':>7}{'after':>7}{'delta':>7}  failing (after)")
    for case in cases:
        split = str(case["split"])
        dirs = DEV if split == "dev" else TEST2
        after = _score_case(case, dirs)
        before_runs = v1.get(str(case["id"]))
        before = sum(before_runs) / len(before_runs) if before_runs else None
        delta = None if before is None else after.pass_rate - before
        flag = "  WORSE" if delta is not None and delta < 0 else ""
        before_txt = "n/a" if before is None else f"{before:.2f}"
        delta_txt = "n/a" if delta is None else f"{delta:+.2f}"
        print(
            f"{case['id']:<6}{split:<7}{case['dialog']:<18}{before_txt:>7}{after.pass_rate:>7.2f}"
            f"{delta_txt:>7}  {','.join(after.failing) or '-'}{flag}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
