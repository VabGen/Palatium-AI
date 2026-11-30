#!/usr/bin/env python
"""beforeReadFile — deny reading files that carry real secret values.

The model context is an exfiltration path: once a key is in a prompt it is in a trace, a
log and a provider. Rule 020 makes secret scanning mandatory *before* data reaches an LLM,
so this hook is the earliest enforceable point for file reads.

Two constraints shape the implementation:

* The hook runs under ``uv run --no-project python`` and therefore **cannot import**
  ``palatium_ai``. Patterns live in ``lib/secret_patterns.py`` — a deliberate mirror of
  ``core/security/secret_scanner.py``; ``scripts/check_hooks_health.py`` asserts parity, so
  drift fails the health gate instead of rotting silently.
* A false deny is expensive: it blocks reading our own documentation. Paths where these
  patterns appear as examples are skipped by ``_is_exempt``.

Contract: ``beforeReadFile`` allows only ``allow``/``deny`` — ``ask`` is not a valid
decision for this event. Any internal error emits ``allow`` (owner rule: a crashed guard
costs a check, not the whole IDE; ``failClosed`` is false for the same reason).
"""

from __future__ import annotations

import json
import sys

from pathlib import Path, PurePath

_HOOKS_ROOT = Path(__file__).resolve().parent
if str(_HOOKS_ROOT) not in sys.path:
    sys.path.insert(0, str(_HOOKS_ROOT))

from lib.secret_patterns import first_match_label  # noqa: E402

# Documentation, tests, env examples and the hooks themselves show these patterns on
# purpose; a deny there would block reading our own rules. The rule *owner* files are the
# same class: they define the patterns, so every pattern matches its own definition (and a
# genuine leak there is still caught by ``scan_text`` on data and the history gitleaks job).
_SKIP_DIR_PARTS: frozenset[str] = frozenset({"docs", "tests", "env", ".cursor"})
_SKIP_FILENAMES: frozenset[str] = frozenset({"secret_scanner.py", "secret_patterns.py"})
_SKIP_SUFFIXES: tuple[str, ...] = (".md", ".rst", ".txt")


def _emit(payload: dict[str, object]) -> None:
    """Write the permission decision as ASCII-safe JSON (Windows-safe)."""
    sys.stdout.write(json.dumps(payload, ensure_ascii=True, separators=(",", ":")))
    sys.stdout.flush()


def _is_exempt(file_path: str) -> bool:
    """Return True when the path is a place where secret patterns are examples, not leaks."""
    pure = PurePath(file_path.replace("\\", "/"))
    if _SKIP_DIR_PARTS.intersection(pure.parts):
        return True
    if pure.name in _SKIP_FILENAMES:
        return True
    return pure.suffix.lower() in _SKIP_SUFFIXES


def _read_stdin_json() -> dict[str, object] | None:
    """Parse the hook stdin payload; ``None`` means absent or unreadable."""
    try:
        raw = sys.stdin.read()
    except Exception:  # noqa: BLE001  # unreadable stdin must not brick file reads
        return None
    if not raw or not raw.strip():
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def main() -> None:
    """Decide whether the file may be handed to the model."""
    payload = _read_stdin_json()
    if payload is None:
        _emit({"permission": "allow"})
        return

    file_path = str(payload.get("file_path") or "")
    content = str(payload.get("content") or "")

    if not content or _is_exempt(file_path):
        _emit({"permission": "allow"})
        return

    label = first_match_label(content)
    if label is None:
        _emit({"permission": "allow"})
        return

    _emit(
        {
            "permission": "deny",
            "user_message": (
                f"Чтение {PurePath(file_path).name} заблокировано: похоже на секрет ({label}). "
                "Замени значение на переменную окружения или удали его, затем повтори."
            ),
        }
    )


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001  # top-level guard: valid JSON beats a crash
        _emit({"permission": "allow"})
