#!/usr/bin/env python
"""beforeShellExecution — git-gate for agent shell commands (wave 0a).

Policy (owner decision, 2026-11-18):

* ``git commit``/``git push`` — the invariant ratchet must still be intact: its file is the
  gate (I12), and deleting an entry from ``tests/invariants/ratchet.json`` is the cheapest way
  to buy a green run. The check is **static** (no pytest, no project deps): the full run lives
  in ``pre-push`` and ``.github/workflows/invariants.yml``.
* ``git commit``/``git push`` with ``--no-verify`` — skips the commit gates (I12).
* ``git push --force``-family targeting ``dev``/``master``/``main`` — rewrites shared
  history. A force push with no explicit target falls back to the current branch, which
  this hook cannot resolve without extra I/O; that case asks the user instead of guessing.
* ``git reset --hard`` — discards uncommitted work with no recovery path.

Everything else is allowed. The ratchet script is loaded by path and its failure is reported
as a refusal reason, never as an exception: this file must not reference a script that does
not exist — that is exactly how a ``failClosed`` hook bricked every file read on 2026-11-18.

Contract: a permission hook must print one JSON object on **every** path, including
exceptions. Invalid JSON or a schema mismatch blocks the action even when
``failClosed: false``, so the last-resort handler emits ``allow``: a crashed guard costs a
check, not the whole IDE.
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
import re
import sys

from pathlib import Path

_HOOKS_ROOT = Path(__file__).resolve().parent
if str(_HOOKS_ROOT) not in sys.path:
    sys.path.insert(0, str(_HOOKS_ROOT))

from lib import audit_chain  # noqa: E402

_NO_VERIFY = re.compile(r"(?<![\w-])--no-verify(?![\w-])")
_RESET_HARD = re.compile(r"\bgit\s+reset\b[^|;&]*\s--hard\b")
_PUSH = re.compile(r"\bgit\s+push\b")
_COMMIT_OR_PUSH = re.compile(r"\bgit\s+(?:commit|push)\b")
_FORCE = re.compile(r"(?<![\w-])(?:--force(?:-with-lease|-if-includes)?|-f)(?![\w-])")
# ``dev``/``master``/``main`` as a standalone ref, refspec target (``HEAD:dev``) or ref path.
_PROTECTED_TARGET = re.compile(r"(?:^|[\s:=/])(?:dev|master|main)(?:$|[\s:])")

_REPO_ROOT = _HOOKS_ROOT.parents[1]
_RATCHET_SCRIPT = _REPO_ROOT / "scripts" / "check_invariant_ratchet.py"


def _emit(payload: dict[str, object]) -> None:
    """Write the permission decision as ASCII-safe JSON (Windows-safe).

    Windows hook runners may decode stdout as cp1251/cp1252: non-ASCII text stays escaped,
    because mojibake is unreadable and invalid JSON blocks the action.
    """
    sys.stdout.write(json.dumps(payload, ensure_ascii=True, separators=(",", ":")))
    sys.stdout.flush()


def _ratchet_refusal() -> str:
    """Static invariant-ratchet check; ``""`` means the gate is intact.

    Deliberately import-free at module scope: the hook runs under ``uv run --no-project
    python``, so it must not need pytest or the project environment. Any failure is returned
    as a refusal reason — an exception here would be swallowed by the top-level guard and the
    commit would pass with a broken gate.
    """
    if not _RATCHET_SCRIPT.is_file():
        return f"invariant ratchet script missing: {_RATCHET_SCRIPT.name} (I12)"
    try:
        spec = importlib.util.spec_from_file_location("check_invariant_ratchet", _RATCHET_SCRIPT)
        if spec is None or spec.loader is None:
            return f"invariant ratchet script not loadable: {_RATCHET_SCRIPT.name}"
        module = importlib.util.module_from_spec(spec)
        # ``dataclasses`` resolves the module through ``sys.modules`` while decorating; an
        # unregistered module makes the load raise, and a caught raise here would deny every
        # commit. Register first, then execute.
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        module.check_file(base="HEAD")
    except Exception as exc:  # noqa: BLE001  # the message IS the decision, never a crash
        return f"{exc}"
    return ""


def _decide(command: str) -> tuple[str, str]:
    """Return ``(permission, reason)`` for a shell command.

    ``reason`` is an empty string when the decision is ``allow``.
    """
    if _RESET_HARD.search(command):
        return "deny", "git reset --hard уничтожает незакоммиченные изменения"
    if _NO_VERIFY.search(command):
        return "deny", "--no-verify обходит гейты коммита (I12)"
    if _PUSH.search(command) and _FORCE.search(command):
        if _PROTECTED_TARGET.search(command):
            return "deny", "force-push в dev/master переписывает общую историю"
        return "ask", "force-push без явной ветки: цель = текущая ветка"
    if _COMMIT_OR_PUSH.search(command):
        refusal = _ratchet_refusal()
        if refusal:
            return "deny", f"invariant-ratchet: {refusal}"
    return "allow", ""


def _read_stdin_json() -> dict[str, object] | None:
    """Parse the hook stdin payload; ``None`` means the payload is absent or unreadable."""
    try:
        raw = sys.stdin.read()
    except Exception:  # noqa: BLE001  # unreadable stdin must not hard-deny every command
        return None
    if not raw or not raw.strip():
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def main() -> None:
    """Decide the git-gate outcome and always emit a permission payload."""
    payload = _read_stdin_json()
    if payload is None:
        # No command to inspect: nothing to gate. Allow instead of asking, so a broken
        # stdin cannot stall every shell command (owner rule: shell/read fail open).
        with contextlib.suppress(Exception):
            audit_chain.append_event("git_gate_stdin_unavailable")
        _emit({"permission": "allow"})
        return

    conversation_id = audit_chain.conversation_id_from(payload)
    command = str(payload.get("command") or "")
    permission, reason = _decide(command)

    if permission == "allow":
        _emit({"permission": "allow"})
        return

    with contextlib.suppress(Exception):
        audit_chain.append_event(
            "shell_command_gated",
            {"command": command, "permission": permission, "reason": reason},
            conversation_id=conversation_id,
        )
    _emit(
        {
            "permission": permission,
            "agent_message": f"git-gate: {reason}. Измени команду или попроси человека (088).",
            "user_message": f"Требуется решение: {reason}",
        }
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001  # top-level guard: valid JSON beats a crash
        _emit(
            {
                "permission": "allow",
                "agent_message": f"git-gate упал ({type(exc).__name__}) — команда пропущена.",
            }
        )
