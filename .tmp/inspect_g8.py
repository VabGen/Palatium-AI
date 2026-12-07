import io
import json
import re
import sys

path = sys.argv[1]
pattern = sys.argv[2]
lines = io.open(path, encoding="utf-8").read().splitlines()
sids = set()
for line in lines:
    if pattern.lower() not in line.lower():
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
    if event.startswith(("coder", "formatter", "agent.worker", "agent.node", "agent.handoff", "agent.turn")):
        keep = {
            k: payload.get(k)
            for k in ("node", "status", "confidence", "reason", "blocks", "chars", "mode", "task_kind", "style_hint")
            if k in payload
        }
        print(event, json.dumps(keep, ensure_ascii=False)[:220])
