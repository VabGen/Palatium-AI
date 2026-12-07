import json, re, sys
p = "ae30f4d9-e5f7-47fd-83e4-30e299938616.jsonl"
hits = []
def walk(o, out):
    if isinstance(o, dict):
        for v in o.values(): walk(v, out)
    elif isinstance(o, list):
        for v in o: walk(v, out)
    elif isinstance(o, str):
        if "source request on a general task" in o or "green | " in o:
            out.append(o)
for i, line in enumerate(open(p, encoding="utf-8")):
    try: obj = json.loads(line)
    except Exception: continue
    out = []
    walk(obj, out)
    for s in out:
        for ln in s.splitlines():
            if re.search(r"\| green \||runs graded|source request on a general|contract value leaked|review card raised|harness errors", ln):
                hits.append((i, ln.strip()))
for i, ln in hits[-40:]:
    print(i, ln)
