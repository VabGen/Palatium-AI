import io
import sys

for raw in sys.argv[1:]:
    lines = io.open(raw, encoding="utf-8").read().splitlines()
    hits = []
    for index, line in enumerate(lines, start=1):
        if ".startswith(" in line or ".endswith(" in line:
            hits.append((index, line.strip()))
    if hits:
        print(f"### {raw}")
        for index, line in hits:
            print(f"{index:5d}: {line}")
