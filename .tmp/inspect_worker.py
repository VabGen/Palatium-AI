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
    if obj.get("event") in {"agent.worker.execution", "coder.run", "coder.llm", "agent.node.end"}:
        payload = dict(obj.get("payload") or {})
        for key in ("thread_id", "task_id", "session_id", "trace_id", "turn_id", "run_id", "environment", "app_name", "app_version", "ts", "signature", "inputs", "outputs"):
            payload.pop(key, None)
        print(obj.get("event"), json.dumps(payload, ensure_ascii=False)[:1200])
