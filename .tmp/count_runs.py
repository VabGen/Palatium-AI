import io
import re
import sys
from pathlib import Path

PASS = re.compile(r"^\s{2}PASS\b")
RED = re.compile(r"^\s{2}RED\b")
TEST = re.compile(r"^\s{2}TEST (GREEN|RED)")


def count(path: Path) -> tuple[int, int]:
    ok = bad = 0
    for line in io.open(path, encoding="utf-8", errors="replace"):
        if PASS.search(line):
            ok += 1
        elif RED.search(line) or re.search(r"TEST RED", line):
            bad += 1
        elif re.search(r"TEST GREEN", line):
            ok += 1
    return ok, bad


for name in sys.argv[1:]:
    ok, bad = count(Path(name))
    total = ok + bad
    share = f"{ok / total:.0%}" if total else "n/a"
    print(f"{name}: green {ok}/{total} ({share})")
