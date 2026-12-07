import io
import json
import re
import sys

path = sys.argv[1]
needle = sys.argv[2]
lines = io.open(path, encoding="utf-8").read().splitlines()
sid = None
for line in lines:
    if needle in line:
        match = re.search(r'"session_id": "([^"]+)"', line)
        if match:
            sid = match.group(1)
            break
print("sid", sid)
for line in lines:
    stripped = line.strip()
    if not stripped.startswith("{") or sid not in stripped:
        continue
    try:
        obj = json.loads(stripped)
    except ValueError:
        continue
    event = obj.get("event", "")
    payload = obj.get("payload") or {}
    if re.search(r"revis|clarif|refus|miss|question|ask_user|hitl", event, re.I) or any(
        key in payload for key in ("revision_feedback", "clarification_question", "clarification_reason", "refusal_reason")
    ):
        print(event, json.dumps(payload, ensure_ascii=False)[:900])
