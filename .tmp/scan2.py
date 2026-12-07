import json
p = "ae30f4d9-e5f7-47fd-83e4-30e299938616.jsonl"
def walk(o, out):
    if isinstance(o, dict):
        for v in o.values(): walk(v, out)
    elif isinstance(o, list):
        for v in o: walk(v, out)
    elif isinstance(o, str):
        out.append(o)
for i, line in enumerate(open(p, encoding="utf-8")):
    if i < 5380 or i > 5430: continue
    try: obj = json.loads(line)
    except Exception: continue
    out = []
    walk(obj, out)
    for s in out:
        if "25/100" in s or "runs graded" in s:
            print("=== line", i, "role:", obj.get("type") or obj.get("role"))
            print(s[:3000])
