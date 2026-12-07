import json
import sys

keys = (
    "cases",
    "green",
    "green_share",
    "tool_selection_ok",
    "total_calls",
    "extra_calls",
    "turns",
    "invented_ids",
    "missing_tool_chain",
    "missing_cite",
    "hitl_violations",
    "tokens_per_turn",
)
for name in sys.argv[1:]:
    data = json.load(open(name, encoding="utf-8"))
    print(f"########## {name}")
    for part in ("dev", "test_aggregate_only"):
        block = data.get(part)
        if not block:
            continue
        print(f"  [{part}]")
        print("   ", {key: block.get(key) for key in keys})
        print("    reasons:", block.get("reason_histogram"))
