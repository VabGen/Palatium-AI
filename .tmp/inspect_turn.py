import io
import json
import re
import sys

path = sys.argv[1]
needle = sys.argv[2]
lines = io.open(path, encoding="utf-8").read().splitlines()
sids = set()
for line in lines:
    if needle not in line:
        continue
    match = re.search(r'"session_id": "([^"]+)"', line)
    if match:
        sids.add(match.group(1))
print("sessions:", sorted(sids))
for line in lines:
    stripped = line.strip()
    if not stripped.startswith("{"):
        continue
    try:
        obj = json.loads(stripped)
    except ValueError:
        continue
    if obj.get("session_id") not in sids:
        continue
    event = obj.get("event", "")
    payload = obj.get("payload") or {}
    if event in {"context.continuity.effective", "agent.turn.reasoning", "formatter.worker_writer", "formatter.worker_writer.fallback"}:
        keep = {
            k: payload.get(k)
            for k in (
                "task_kind",
                "intent_task_kind",
                "reason",
                "reasoning",
                "grounding",
                "answer_source",
                "routing_reasoning",
                "selected_strategy",
                "blocks",
            )
            if k in payload
        }
        print(event, json.dumps(keep, ensure_ascii=False)[:700])
    elif event.startswith(("agent.handoff", "agent.worker.execution")):
        print(event, json.dumps({k: payload.get(k) for k in ("reason", "confidence", "chars") if k in payload}, ensure_ascii=False))
