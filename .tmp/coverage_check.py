"""Which L cases still lack post-cut artifacts?"""

from __future__ import annotations

import sys

from pathlib import Path

sys.path.insert(0, "scripts")

from palatium_ai.application.agents.evals.agent_l import load_cases

DEV_DIRS = ["tests/fixtures/agent_p8/step0/edms", "tests/fixtures/agent_p8/step0/files"]
TEST2_DIRS = [
    "tests/fixtures/agent_p8/step0/test2_profile_valid",
    "tests/fixtures/agent_p8/step0/test2_profile_expired",
    "tests/fixtures/agent_p8/step0/test2_files",
    "tests/fixtures/agent_p8/step0/test2_code",
]
TEST_DIRS = ["tests/fixtures/agent_p8/test_no_file", "tests/fixtures/agent_p8/test_thread"]


def report(name: str, case_file: str, dirs: list[str], split: str) -> None:
    cases = [case for case in load_cases(Path(case_file)) if case["split"] == split]
    print(f"== {name}: {len(cases)} cases")
    complete = 0
    for case in cases:
        hits = 0
        for directory in dirs:
            hits += len(list(Path(directory).glob(f"{case['dialog']}__{case['state']}__{case['sed']}__r*.json")))
        if hits < 5:
            print(f"  {case['id']:>5} {case['dialog']:<16} runs={hits}")
        else:
            complete += 1
    print(f"   complete: {complete}/{len(cases)}")


report("dev", "tests/fixtures/agent_l/cases.jsonl", DEV_DIRS, "dev")
report("test2", "tests/fixtures/agent_l_test2/cases.jsonl", TEST2_DIRS, "test2")
report("test", "tests/fixtures/agent_l/cases.jsonl", TEST_DIRS, "test")
