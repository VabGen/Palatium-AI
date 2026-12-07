import io
import json

p = "tests/golden/fixtures/turn_latency_p95_2026-11-26.json"
d = json.load(io.open(p, encoding="utf-8"))
d["unmeasured"]["general_request"] = {
    "why": (
        "No measured path: this row is new (P7 step 3, owner 2026-12-07) and no cache-free per-node "
        "capture of a neutral turn exists yet. The 30 s budget is a design ceiling sized by the call "
        "axis (4 pass-path calls + one revision), not by a p95 sum from this fixture."
    ),
    "owner": "P7 step 3 live G-dev/G-test series (next measurement run)",
}
io.open(p, "w", encoding="utf-8", newline="\n").write(json.dumps(d, ensure_ascii=False, indent=2) + "\n")
print(sorted(d["unmeasured"]))
