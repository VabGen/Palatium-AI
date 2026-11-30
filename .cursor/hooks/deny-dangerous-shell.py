#!/usr/bin/env python
"""beforeShellExecution — deny destructive shell commands (no external tools).

Scope is two layers of the same prohibition:

* hard shell deny — mass destruction and force-push, blocked before the command runs;
* workflow checks — ``gate_commit.py`` adds branch-target, ``--no-verify``, ``reset --hard``
  and ratchet validation, which need to inspect the command line rather than the text.

The force-push pattern is intentionally duplicated across both layers: this one is the
fail-closed net (no git state needed, no network), the other is the policy check. Removing
it here would turn a hard deny into an advisory one, which 020 forbids.

Contract: a permission hook must print one JSON object on **every** path. Invalid JSON or a
schema mismatch blocks the action even with ``failClosed: false``, so crashes emit
``allow`` — the guard costs a check, not the whole IDE (owner rule, 2026-11-18).
"""

from __future__ import annotations

import contextlib
import json
import re
import sys

from pathlib import Path

_HOOKS_ROOT = Path(__file__).resolve().parent
if str(_HOOKS_ROOT) not in sys.path:
    sys.path.insert(0, str(_HOOKS_ROOT))

from lib import audit_chain  # noqa: E402

DENY_PATTERNS: tuple[str, ...] = (
    r"rm\s+-rf\s+/",
    r"curl\s.*\|\s*bash",
    r"wget\s.*\|\s*sh",
    r":\(\)\{ :\|:& \};:",
    r"DROP\s+TABLE",
    r"DROP\s+DATABASE",
    r"git\s+push\b.*(--force\b|\s-f\b)",
)

#: Utilities that PowerShell and cmd do not ship. Deliberately **not** in ``DENY_PATTERNS``:
#: a wrong tool name is a wasted command, not a destructive one, so the decision stays
#: ``allow`` and only the message changes. Blocking here would turn a typo into a policy
#: violation and make the agent ask a human to retype ``head`` as ``Get-Content``.
#:
#: Aliases are excluded even though they look Unix-y: PowerShell aliases ``cat``, ``ls``,
#: ``rm``, ``cp``, ``mv``, ``sort``, ``ps``, ``kill``, ``echo``, ``pwd``, ``type`` — warning
#: on those would fire on correct commands. ``curl``/``wget`` ship with Windows 10+.
UNIX_ONLY_REPLACEMENTS: dict[str, str] = {
    "head": "Get-Content <файл> -TotalCount N  (или <команда> | Select-Object -First N)",
    "tail": "Get-Content <файл> -Tail N  (или Select-Object -Last N)",
    "grep": "Select-String -Pattern <regex> <файл>  (или rg)",
    "sed": "(Get-Content <файл>) -replace '<regex>','<замена>'",
    "awk": "ForEach-Object / Import-Csv",
    "xargs": "ForEach-Object",
    "chmod": "icacls",
    "chown": "icacls",
    "uniq": "Get-Unique",
    "wc": "Measure-Object -Line -Word -Character",
    "tr": "-replace / .Replace()",
    "cut": "-split / Split-Path",
    "which": "Get-Command",
    "touch": "New-Item -ItemType File",
    "ln": "New-Item -ItemType SymbolicLink",
    "find": "Get-ChildItem -Recurse -Filter",
}

#: Pipeline/statement separators: a utility is a *command* only at the head of a segment.
_SEGMENT_SPLIT = re.compile(r"\|\||&&|[|;\r\n]")
#: Quoted text is an argument, not a command: ``rg "head|tail"`` must not see ``tail`` at the
#: head of a segment. Masked before splitting, so separators inside quotes stop splitting.
_QUOTED_SPAN = re.compile(r'"[^"]*"|\'[^\']*\'')
#: An explicit unix shell means the command is handed to bash/wsl, where the utility exists.
_UNIX_SHELL_PREFIX = re.compile(r"^(?:wsl(?:\.exe)?|bash|sh|zsh|fish)\b", re.IGNORECASE)
_SUDO_PREFIX = re.compile(r"^(?:sudo|doas)\s+", re.IGNORECASE)


def _command_heads(command: str) -> list[str]:
    """First word of every pipeline segment — the only position where a utility is invoked."""
    heads: list[str] = []
    for segment in _SEGMENT_SPLIT.split(_QUOTED_SPAN.sub('""', command)):
        segment = segment.strip().lstrip("(&").strip()
        while True:
            sudo = _SUDO_PREFIX.match(segment)
            if sudo is None:
                break
            segment = segment[sudo.end() :].strip()
        if not segment:
            continue
        heads.append(segment.split()[0].strip("\"'"))
    return heads


def unix_only_utility(command: str) -> tuple[str, str] | None:
    """Return ``(utility, PowerShell equivalent)`` for a wrong-shell utility, or ``None``.

    ``rg "head"`` and ``git log --grep=tail`` stay quiet: the words are arguments, not the
    head of a segment. A command explicitly handed to ``wsl``/``bash``/``sh`` also stays
    quiet — the utility exists there.
    """
    if _UNIX_SHELL_PREFIX.match(command.strip()):
        return None
    for head in _command_heads(command):
        replacement = UNIX_ONLY_REPLACEMENTS.get(head.lower())
        if replacement is not None:
            return head.lower(), replacement
    return None


def _warning_message(utility: str, replacement: str) -> str:
    return (
        f"PowerShell не знает `{utility}` — команда упадёт с CommandNotFoundException. "
        f"Эквивалент: {replacement}. Команда разрешена: это предупреждение, не запрет."
    )


def _emit(payload: dict[str, object]) -> None:
    """Write the permission decision as ASCII-safe JSON (Windows-safe)."""
    sys.stdout.write(json.dumps(payload, ensure_ascii=True, separators=(",", ":")))
    sys.stdout.flush()


def _read_stdin_json() -> dict[str, object] | None:
    """Parse the hook stdin payload; ``None`` means absent or unreadable."""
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
    """Block mass-destruction commands; always emit a permission decision."""
    payload = _read_stdin_json()
    if payload is None:
        with contextlib.suppress(Exception):
            audit_chain.append_event("shell_hook_stdin_unavailable")
        _emit({"permission": "allow"})
        return

    conversation_id = audit_chain.conversation_id_from(payload)
    command = str(payload.get("command") or "")
    for pattern in DENY_PATTERNS:
        if re.search(pattern, command, flags=re.IGNORECASE):
            with contextlib.suppress(Exception):
                audit_chain.append_event(
                    "shell_command_denied",
                    {"command": command, "reason": "деструктивная/опасная операция"},
                    conversation_id=conversation_id,
                )
            _emit(
                {
                    "permission": "deny",
                    "agent_message": (
                        "Команда заблокирована политикой ZeroTrust Agent Platform (деструктивная/опасная операция)."
                    ),
                    "user_message": f"Заблокирована потенциально опасная команда: {command}",
                }
            )
            return

    wrong_shell = unix_only_utility(command)
    if wrong_shell is not None:
        utility, replacement = wrong_shell
        message = _warning_message(utility, replacement)
        with contextlib.suppress(Exception):
            audit_chain.append_event(
                "shell_command_unix_only_warning",
                {"command": command, "utility": utility},
                conversation_id=conversation_id,
            )
        # Advisory only: the permission stays ``allow``. The message is what helps — the
        # command still runs and still fails, but the agent learns the PowerShell name.
        sys.stderr.write(f"WARNING shell: {message}\n")
        _emit({"permission": "allow", "agent_message": message})
        return

    _emit({"permission": "allow"})


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001  # top-level guard: valid JSON beats a crash
        _emit(
            {
                "permission": "allow",
                "agent_message": f"beforeShellExecution упал ({type(exc).__name__}) — команда пропущена.",
            }
        )
