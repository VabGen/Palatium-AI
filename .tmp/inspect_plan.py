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
    payload = obj.get("payload") or {}
    if isinstance(payload, dict) and "plan" in payload:
        print(obj.get("event"), json.dumps(payload.get("plan"), ensure_ascii=False)[:500])
