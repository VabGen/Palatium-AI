import io
import json
import re
import sys

path = sys.argv[1]
needle = sys.argv[2]
keys = (
    "attachment",
    "attachment_chars",
    "attachment_scope",
    "attachments",
    "evidence_chars",
    "context_chars",
    "fence_chars",
    "grounding",
    "answer_source",
    "task_kind",
)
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
    payload = obj.get("payload") or {}
    present = {key: payload[key] for key in keys if key in payload}
    if present:
        print(obj.get("event"), json.dumps(present, ensure_ascii=False)[:300])
