"""Per-case dev delta: baseline_v1 (pre-cut runs) vs post-cut artifacts."""

from __future__ import annotations

import json
import sys

from pathlib import Path

sys.path.insert(0, "scripts")

from grade_agent_l import collect_turns  # noqa: E402
from palatium_ai.application.agents.evals.agent_l import failed_checks, grade_case, load_cases  # noqa: E402

BASELINE = Path("tests/fixtures/agent_l/baseline_v1.json")
DEV_DIRS = ("tests/fixtures/agent_p8/step0/edms", "tests/fixtures/agent_p8/step0/files")

baseline = json.loads(BASELINE.read_text(encoding="utf-8"))["cases"]
cases = load_cases(Path("tests/fixtures/agent_l/cases.jsonl"))

worse: list[str] = []
better: list[str] = []
tot_before = 0
tot_after = 0
for case in cases:
    if case["split"] != "dev":
        continue
    turns = collect_turns(case, DEV_DIRS)
    graded = grade_case(case, turns)
    passed_n = round(graded['pass_rate'] * len(turns))
    passed = [1] * passed_n
    before = [1 if value else 0 for value in baseline[str(case["id"])]]
    tot_before += sum(before)
    tot_after += sum(passed)
    if sum(passed) < sum(before):
        worse.append(f"{case['id']} {sum(before)}/5->{sum(passed)}/5 turns={len(turns)}")
    elif sum(passed) > sum(before):
        better.append(f"{case['id']} {sum(before)}/5->{sum(passed)}/5")

print("WORSE:", ", ".join(worse) or "none")
print("BETTER:", ", ".join(better) or "none")
print(f"TOTAL dev {tot_before}/200 -> {tot_after}/200")
