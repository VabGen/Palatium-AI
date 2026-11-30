#!/usr/bin/env python
"""afterFileEdit — log secret patterns in the text the agent just wrote.

An ``afterFileEdit`` hook cannot deny: the write already happened. Its job is to make the
leak visible in the Hooks output channel and in ``.cursor/logs/security-events.log`` before
the text reaches a commit or a prompt.

The pattern set is ``lib/secret_patterns.py`` — the same one ``beforeReadFile`` uses, so a
secret is caught whether it enters the repo by reading or by writing (020).
"""

from __future__ import annotations

import contextlib
import json
import sys
import time

from pathlib import Path

_HOOKS_ROOT = Path(__file__).resolve().parent
if str(_HOOKS_ROOT) not in sys.path:
    sys.path.insert(0, str(_HOOKS_ROOT))

from lib import audit_chain  # noqa: E402
from lib.secret_patterns import first_match_label  # noqa: E402

_LOG_DIR = Path(__file__).resolve().parents[2] / "logs"
_LOG_FILE = _LOG_DIR / "security-events.log"


def _read_stdin_json() -> dict[str, object] | None:
    """Parse the hook stdin payload; ``None`` means absent or unreadable."""
    try:
        raw = sys.stdin.read()
    except Exception:  # noqa: BLE001  # a non-permission hook must never break the edit flow
        return None
    if not raw or not raw.strip():
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def _inserted_text(payload: dict[str, object]) -> str:
    """Concatenate the ``new_string`` part of every edit in the payload."""
    edits = payload.get("edits")
    if not isinstance(edits, list):
        return ""
    parts = [str(edit.get("new_string") or "") for edit in edits if isinstance(edit, dict)]
    return "\n".join(parts)


def _append_log(line: str) -> None:
    """Append one line to the security event log, never raising into the hook."""
    with contextlib.suppress(OSError):
        _LOG_DIR.mkdir(parents=True, exist_ok=True)
        with _LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(f"[{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}] {line}\n")


def main() -> None:
    """Report a secret pattern if the edited text contains one."""
    payload = _read_stdin_json()
    if payload is None:
        print("{}")
        return

    file_path = str(payload.get("file_path") or "")
    text = _inserted_text(payload)
    if not text:
        print("{}")
        return

    label = first_match_label(text)
    if label is None:
        print("{}")
        return

    _append_log(f"SECRET_PATTERN_MATCH pattern={label} file={file_path}")
    with contextlib.suppress(Exception):
        audit_chain.append_event(
            "secret_pattern_match",
            {"pattern": label, "file_path": file_path},
            conversation_id=audit_chain.conversation_id_from(payload),
        )
    sys.stderr.write(
        f"WARNING secret-scan: {file_path} содержит паттерн секрета ({label}). "
        "Замени значение на env-переменную до коммита (020).\n"
    )
    print("{}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001  # afterFileEdit output must stay valid JSON
        sys.stderr.write(f"secret-scan hook failed: {type(exc).__name__}\n")
        print("{}")
