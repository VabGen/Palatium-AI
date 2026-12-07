import re
import sys


def per_case(path):
    out = {}
    for line in open(path, encoding="utf-8"):
        match = re.match(r"\|\s*(H\d+)\s*\|[^|]*\|\s*(\d+)/(\d+)\s*\|", line)
        if match:
            out[match.group(1)] = (int(match.group(2)), int(match.group(3)))
    return out


before = per_case(sys.argv[1])
after = per_case(sys.argv[2])
print("case | before | after | delta")
total_before = total_after = 0
for case in sorted(before, key=lambda c: int(c[1:])):
    b = before[case][0]
    a = after.get(case, (0, 0))[0]
    total_before += b
    total_after += a
    mark = "" if a >= b else "  <-- WORSE"
    if a != b:
        print(f"{case} | {b}/5 | {a}/5 | {a - b:+d}{mark}")
print(f"TOTAL green runs: {total_before} -> {total_after}")
