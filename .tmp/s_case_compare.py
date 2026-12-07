import glob
import json
import os
import re
import sys


def summarise(root):
    out = {}
    for case_dir in sorted(glob.glob(os.path.join(root, "S*"))):
        case = os.path.basename(case_dir)
        calls = 0
        runs = 0
        with_calls = 0
        for run_path in sorted(glob.glob(os.path.join(case_dir, "run_*.json"))):
            data = json.load(open(run_path, encoding="utf-8"))
            runs += 1
            call_count = data.get("calls", 0)
            calls += call_count
            if call_count > 0:
                with_calls += 1
        out[case] = (runs, calls, with_calls)
    return out


def by_number(mapping):
    return dict(sorted(mapping.items(), key=lambda kv: int(re.sub(r"\D", "", kv[0]))))


baseline = by_number(summarise("artifacts/agent_s/live"))
after = {}
after.update(summarise("artifacts/agent_s/after_b_dev3"))
after.update(summarise("artifacts/agent_s/after_b_test3"))
after = by_number(after)

print("case | base_runs | base_calls | base_with_calls | after_runs | after_calls | after_with_calls")
for case in sorted(set(baseline) | set(after), key=lambda c: int(re.sub(r"\D", "", c))):
    b = baseline.get(case, (0, 0, 0))
    a = after.get(case, (0, 0, 0))
    print(f"{case} | {b[0]} | {b[1]} | {b[2]} | {a[0]} | {a[1]} | {a[2]}")

lost = [
    c
    for c in after
    if after[c][3 - 1] < baseline.get(c, (0, 0, 0))[2] and baseline.get(c, (0, 0, 0))[2] > 0
]
losing_any = [
    c
    for c in baseline
    if baseline[c][2] > after.get(c, (0, 0, 0))[2]
]
print()
print("runs-with-calls decreased:", losing_any)
