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
terms = re.compile(sys.argv[3], re.I)
for line in lines:
    stripped = line.strip()
    if not stripped.startswith("{") or sid not in stripped:
        continue
    if not terms.search(stripped):
        continue
    try:
        obj = json.loads(stripped)
    except ValueError:
        continue
    payload = obj.get("payload") or {}
    slim = {
        key: payload[key]
        for key in payload
        if not isinstance(payload[key], (dict, list)) and key not in {"thread_id", "task_id", "session_id", "trace_id", "turn_id", "run_id", "environment", "app_name", "app_version", "ts"}
    }
    print(obj.get("event"), obj.get("func_name"), json.dumps(slim, ensure_ascii=False)[:500])
