import re
import sys

PATTERN = re.compile(r"\|\s*([GHSN]\d+[ab]?)\s*\|[^|]*\|[^|]*\|\s*(\d+)/(\d+)\s*\|\s*(\d+)\s*\|")


def per_case(path):
    out = {}
    for line in open(path, encoding="utf-8"):
        match = PATTERN.match(line)
        if match:
            out[match.group(1)] = int(match.group(2))
    return out


before = per_case(sys.argv[1])
after = per_case(sys.argv[2])
order = lambda c: (c[0], int(re.sub(r"\D", "", c)))
worse = []
better = []
for case in sorted(set(before) | set(after), key=order):
    b = before.get(case)
    a = after.get(case)
    if b is None or a is None:
        continue
    if a < b:
        worse.append(f"{case} {b}/5->{a}/5")
    elif a > b:
        better.append(f"{case} {b}/5->{a}/5")
print("WORSE:", ", ".join(worse) or "none")
print("BETTER:", ", ".join(better) or "none")
print(f"TOTAL: {sum(before.values())}/{5 * len(before)} -> {sum(after.values())}/{5 * len(after)}")
