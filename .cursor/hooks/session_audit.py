#!/usr/bin/env python
"""stop — hash-chained record that an agent session ended.

Replaces ``session-audit-log.sh``: on Windows Cursor runs hook commands through PowerShell,
where ``bash`` resolves to WSL and a ``d:...`` path does not exist — the script never
started, so the audit trail silently had no session boundaries (040).

The event carries the conversation id and the loop/status fields the ``stop`` event
provides. No payload, no message text: audit records *that* a session ended, not what it
discussed (020).
"""

from __future__ import annotations

import contextlib
import json
import sys

from pathlib import Path

_HOOKS_ROOT = Path(__file__).resolve().parent
if str(_HOOKS_ROOT) not in sys.path:
    sys.path.insert(0, str(_HOOKS_ROOT))

from lib import audit_chain  # noqa: E402


def _read_stdin_json() -> dict[str, object] | None:
    """Parse the hook stdin payload; ``None`` means absent or unreadable."""
    try:
        raw = sys.stdin.read()
    except Exception:  # noqa: BLE001  # a stop hook must never fail the session
        return None
    if not raw or not raw.strip():
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def main() -> None:
    """Append the session-stop event and emit an empty (valid) stop payload."""
    payload = _read_stdin_json() or {}
    with contextlib.suppress(Exception):
        audit_chain.append_event(
            "session_stop",
            {
                "status": str(payload.get("status") or "unknown"),
                "loop_count": payload.get("loop_count"),
            },
            conversation_id=audit_chain.conversation_id_from(payload),
        )
    print("{}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001  # stop-hook output must stay valid JSON
        sys.stderr.write(f"session-audit hook failed: {type(exc).__name__}\n")
        print("{}")
