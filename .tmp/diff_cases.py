import io
import re
import sys

from pathlib import Path

CASES = re.compile(r"^\| (G\d+) \| ([a-z]+) \| ([a-z_]+) \| (\d+)/(\d+) \| (\d+) \| (\d+) \| (\d+) \| (.*?) \|")


def parse(path: Path) -> tuple[dict[str, dict], dict[str, str]]:
    rows: dict[str, dict] = {}
    agg: dict[str, str] = {}
    for line in io.open(path, encoding="utf-8").read().splitlines():
        match = CASES.match(line)
        if match:
            case, kind, state, green, runs, src, leak, review, reason = match.groups()
            rows[case] = {
                "kind": kind,
                "state": state,
                "green": int(green),
                "runs": int(runs),
                "src": int(src),
                "leak": int(leak),
                "review": int(review),
                "reason": reason.strip(),
            }
            continue
        for key in ("green", "source request on a general task (primary)", "contract value leaked into an unrelated answer", "review card raised"):
            if line.startswith(f"| {key} |"):
                agg[key] = line.split("|")[2].strip()
    return rows, agg


before_rows, before_agg = parse(Path(sys.argv[1]))
after_rows, after_agg = parse(Path(sys.argv[2]))
print("BEFORE", before_agg)
print("AFTER ", after_agg)
print()
print("| case | state | до | после | источник до/после | review до/после |")
print("| --- | --- | --- | --- | --- | --- |")
for case in before_rows:
    b = before_rows[case]
    a = after_rows.get(case)
    if a is None:
        continue
    mark = ""
    if a["green"] < b["green"]:
        mark = " **WORSE**"
    elif a["green"] > b["green"]:
        mark = " better"
    print(
        f"| {case} | {b['state']} | {b['green']}/{b['runs']} | {a['green']}/{a['runs']} | "
        f"{b['src']}/{a['src']} | {b['review']}/{a['review']} |{mark}"
    )
