"""GREEN before/after per Agent N / H suite, with the worsened list.

Before = the frozen baselines (``docs/AGENT_H*_BASELINE.md``, ``n_final.md`` from the
2026-12-05 run). After = the 2026-12-06 step-2 runs. Rows are read from each report's
per-case rollup, so the numbers are the grader's own, not a re-count.
"""

from __future__ import annotations

import re
from pathlib import Path

ROW = re.compile(r"^\| (N\d+[ab]?|H\d+) \| [^|]+ \| (\d+)/(\d+) \|")
NROW = re.compile(r"^\| (N\d+[ab]?) \| (\d+)/(\d+) \|")


def greens(path: Path) -> dict[str, tuple[int, int]]:
    out: dict[str, tuple[int, int]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = ROW.match(line) or NROW.match(line)
        if not m:
            continue
        out[m.group(1)] = (int(m.group(2)), int(m.group(3)))
    return out


SUITES = (
    ("N1–N10 (Agent N)", Path.home() / "AppData/Local/Temp/palatium_baseline/n_final.md", Path(".tmp/p7step2/AGENT_N_final.md")),
    ("H1–H20 dev", Path("docs/AGENT_H_BASELINE.md"), Path(".tmp/p7step2/AGENT_H_DEV_final.md")),
    ("H21–H40 test", Path("docs/AGENT_H_TEST_BASELINE.md"), Path(".tmp/p7step2/AGENT_H_TEST_final.md")),
    ("H41–H60 heldout", Path("docs/AGENT_H_HELDOUT_BASELINE.md"), Path(".tmp/p7step2/AGENT_H_HELDOUT_final.md")),
)

tally_before = tally_after = 0
worse: list[str] = []
better: list[str] = []
same_red: list[str] = []

for name, before_path, after_path in SUITES:
    before = greens(before_path)
    after = greens(after_path)
    b_total = sum(v[1] for v in before.values())
    a_total = sum(v[1] for v in after.values())
    b_green = sum(v[0] for v in before.values())
    a_green = sum(v[0] for v in after.values())
    tally_before += b_green
    tally_after += a_green
    print(f"\n{name}: GREEN {b_green}/{b_total} ({100 * b_green / b_total:.0f}%) -> {a_green}/{a_total} ({100 * a_green / a_total:.0f}%)")
    for case in sorted(set(before) | set(after), key=lambda c: (c[0], int(re.sub(r"\D", "", c)))):
        b = before.get(case)
        a = after.get(case)
        if b is None or a is None:
            print(f"  {case:5s} MISSING before={b} after={a}")
            continue
        if a[0] < b[0]:
            worse.append(f"{name} {case}: {b[0]}/{b[1]} -> {a[0]}/{a[1]}")
            mark = "WORSE"
        elif a[0] > b[0]:
            better.append(f"{name} {case}: {b[0]}/{b[1]} -> {a[0]}/{a[1]}")
            mark = "better"
        else:
            mark = "same"
            if a[0] != a[1]:
                same_red.append(case)
        print(f"  {case:5s} {b[0]}/{b[1]} -> {a[0]}/{a[1]}  {mark}")

print(f"\nTOTAL GREEN: {tally_before} -> {tally_after} (delta {tally_after - tally_before:+d})")
print("WORSE cases:")
for line in worse:
    print("  " + line)
print("BETTER cases:")
for line in better:
    print("  " + line)
