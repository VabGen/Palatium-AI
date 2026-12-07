"""Compare two Agent H reports case by case (baseline vs after)."""

from __future__ import annotations

import re
import sys


def table(path: str) -> dict[str, tuple[int, int, str]]:
    rows: dict[str, tuple[int, int, str]] = {}
    for line in open(path, encoding="utf-8"):
        m = re.match(r"\|\s*(H\d+)\s*\|([^|]*)\|\s*(\d+)/(\d+)\s*\|", line)
        if m:
            rows[m.group(1)] = (int(m.group(3)), int(m.group(4)), m.group(2).strip())
    return rows


base = table(sys.argv[1])
after = table(sys.argv[2])
regress: list[tuple[str, int, int]] = []
improved: list[tuple[str, int, int]] = []
for case in sorted(base, key=lambda x: int(x[1:])):
    b = base[case][0]
    a = after.get(case, (0, 5, ""))[0]
    if a < b:
        regress.append((case, b, a))
    if a > b:
        improved.append((case, b, a))
    print(f"{case:4s} {b}/5 -> {a}/5  {after.get(case, ('', '', ''))[2]}")
print("total base", sum(v[0] for v in base.values()), "after", sum(v[0] for v in after.values()))
print("regressions", regress)
print("improved", improved)
