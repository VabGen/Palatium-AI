"""Print the dialog/state/sed combos needed by an L split."""

from __future__ import annotations

import sys

from collections import defaultdict

from pathlib import Path

from palatium_ai.application.agents.evals.agent_l import load_cases

split = sys.argv[1]
case_file = sys.argv[2]
combos: dict[tuple[str, str, str], list[str]] = defaultdict(list)
for case in load_cases(Path(case_file)):
    if case["split"] != split:
        continue
    combos[(case["dialog"], case["state"], case["sed"])].append(str(case["id"]))

for key, ids in sorted(combos.items()):
    print(f"{key[0]} | {key[1]} | {key[2]} | {len(ids)} cases | {','.join(ids)}")
print("combos:", len(combos), "cases:", sum(len(v) for v in combos.values()))
