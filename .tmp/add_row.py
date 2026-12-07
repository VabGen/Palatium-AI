import io
import json

p = "tests/contract/fixtures/turn_healthy_calls.json"
d = json.load(io.open(p, encoding="utf-8"))
d["rows"]["general_request"] = {
    "evidence": "derived",
    "source": (
        "P7 step 3 row (owner 2026-12-07): intent 1 + worker 1 + critic 0-1 + writer 1 on the pass path; "
        "one revision adds worker + critic (revision_calls = 2). The row is sized 4 + 2 x 2 = 8 so a "
        "revision cannot exhaust a neutral ask into honest_exit (condition 3: no template refusals)"
    ),
    "components": {"intent": 1, "continuation": 0, "worker": 1, "critic": 1, "writer": 1},
}
d["rows"] = {k: d["rows"][k] for k in sorted(d["rows"])}
io.open(p, "w", encoding="utf-8", newline="\n").write(json.dumps(d, ensure_ascii=False, indent=2) + "\n")
print(list(d["rows"]))
