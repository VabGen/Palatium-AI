import json, pathlib
for name, root in (("BEFORE", "tests/fixtures/agent_p7/diagnosis"), ("FINAL", ".tmp/p7step2/diagnosis_final")):
    n = leaked = review = 0
    for p in pathlib.Path(root).glob("*.json"):
        raw = json.loads(p.read_text(encoding="utf-8"))
        if raw.get("source") != "agent_p7_diagnosis":
            continue
        for t in raw.get("turns") or []:
            if t.get("phase", "dialog") != "dialog":
                continue
            n += 1
            if t.get("leaks"):
                leaked += 1
            if t.get("requires_review"):
                review += 1
    print(f"{name}: dialog turns={n} product-leaks={leaked} requires_review={review}")
