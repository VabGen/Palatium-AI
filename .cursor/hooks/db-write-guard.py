#!/usr/bin/env python
"""beforeShellExecution — a DB-mutating tool runs only behind the disposable-target guard.

The incident this closes: an agent session inherited ``env/.env`` (the working compose
database) and a bare ``alembic upgrade head`` reached real data. ``scripts/db_target_guard.py``
is the authority on *where* a command points; this hook is the authority on *whether* the
guard was consulted at all.

Three rules, deliberately separate:

* **Guard required.** ``alembic``, ``psql``, ``createdb``, ``dropdb``, ``pg_restore`` must be
  preceded, in the same command string, by ``… uv run python scripts/db_target_guard.py && …``.
  A command that merely *mentions* the guard path (``rg db_target_guard.py``) does not count:
  the guard has to be the thing being run.
* **Irreversible SQL stays refused.** ``DROP TABLE/DATABASE/SCHEMA`` and ``TRUNCATE`` are
  denied even behind the guard. The pre-existing ``deny-dangerous-shell.py`` also refuses
  ``DROP``; this hook repeats it rather than relaxing it, so a later edit to the other hook
  cannot silently widen the surface. Guarding a migration is a normal operation; dropping a
  table is not an operation an agent performs on any database.
* **A declared target must be disposable.** A command that *states* its target inline
  (``POSTGRES_PORT=5434``, ``POSTGRES_DB=postgres``) is judged by the same markers the guard
  uses. An undeclared target is left to the guard: this process runs in the IDE environment,
  which is not the shell's, so reading ``os.environ`` here would miss the command's own
  assignment and deny commands that did set the target correctly.

What counts as "invoked" (and what does not):

* the *executed head* of every statement only — ``git log -- alembic/``, ``grep alembic``,
  ``cat alembic.ini`` mention the word without running it;
* through known prefixes: ``sudo``, ``env FOO=1``, ``time``, ``timeout 5``, ``nohup``,
  ``command``, ``uv run [flags]``, ``python [flags]``, and leading ``KEY=value`` assignments;
* through known launchers: ``bash -c``, ``sh -c``, ``zsh -lc``, ``cmd /c``,
  ``powershell -Command``, ``pwsh -c``, ``wsl -e`` are unwrapped and re-parsed (up to a small
  depth), so ``bash -c "alembic upgrade head"`` is the same violation;
* through containers: ``docker exec <c> psql``, ``docker compose exec <svc> psql``,
  ``docker run <img> psql`` (same for ``podman``) are resolved to the inner command.

What is *not* covered, by design (documented in ``memory-max-pro`` §17): a tool invoked by a
script/Makefile/alias (``make migrate``, ``./migrate.sh``, ``bash migrate.sh``), through
``ssh``/``kubectl exec``, through a shell substitution (``$(...)``), or from Python code
(``python -c "…alembic…"``). This hook sees only the command line; the guard remains the
authority on the target, and AGENTS.md keeps ``db_target_guard.py`` as the contract.

Contract (as for every permission hook, owner rule 2026-11-18): print exactly one JSON object
on **every** path, including a crash. A guard that bricks the IDE is a worse failure than the
one it prevents, so anything unexpected emits ``allow`` — the guard itself still refuses the
actual target.

Boundaries: the command string is untrusted data. It is parsed, never executed, and never
logged verbatim (it may carry a DSN with a password — 020/040); audit records name the rule
only.
"""

from __future__ import annotations

import contextlib
import json
import re
import sys

from collections.abc import Callable
from pathlib import Path

_HOOKS_ROOT = Path(__file__).resolve().parent
if str(_HOOKS_ROOT) not in sys.path:
    sys.path.insert(0, str(_HOOKS_ROOT))

from lib import audit_chain  # noqa: E402

#: Tools that can mutate a database schema or its rows.
DB_TOOLS: frozenset[str] = frozenset({"alembic", "psql", "createdb", "dropdb", "pg_restore"})

#: The pre-flight guard script; it must be **run**, not merely named.
GUARD_SCRIPT = "db_target_guard.py"

#: Irreversible statements: refused on any target, guard or not. ``truncate(`` is the numeric
#: function, not the statement, and must not be refused as DDL.
_IRREVERSIBLE_SQL = re.compile(r"(?i)\b(?:drop\s+(?:table|database|schema)|truncate\b(?!\s*\())")

#: Inline target declarations: ``KEY=value`` (POSIX/uv/CI) and ``$env:KEY='value'`` (PowerShell).
_INLINE_ASSIGN = re.compile(r"(?i)(?:^|[\s;&|])(?:\$env:)?(POSTGRES_PORT|POSTGRES_DB)\s*=\s*['\"]?([^'\"\s;&|]+)")

DISPOSABLE_PORT = "55432"
DISPOSABLE_DB_SUFFIX = "_disposable"

#: ``KEY=value`` and ``$env:KEY=value`` are environment prefixes, not commands.
_ASSIGNMENT = re.compile(r"^(?:\$env:)?[A-Za-z_][A-Za-z0-9_]*=")

#: Quoting styles: POSIX single/double and PowerShell backtick.
_QUOTES = frozenset({"'", '"', "`"})

#: Statement/segment boundaries. ``&&``/``||`` matter: ``guard && tool`` is the only accepted order.
_SEPARATORS = frozenset({";", "&", "|", "\n"})

#: Commands that only wrap another command; the real head is behind them.
_SIMPLE_PREFIXES = frozenset({"time", "nohup", "command", "builtin", "exec"})

#: Package launchers: ``uv run [flags] <tool>``.
_LAUNCHERS = frozenset({"uv", "poetry", "pdm", "hatch"})
_LAUNCHER_VALUE_FLAGS = frozenset(
    {
        "-p",
        "--python",
        "--with",
        "--project",
        "--directory",
        "--group",
        "--extra",
        "--index",
        "--index-url",
        "--reinstall-package",
    }
)
_PYTHON = re.compile(r"^python(?:\d+(?:\.\d+)?)?(?:\.exe)?$", re.IGNORECASE)
#: Python flags that consume the next token; skipping it also skips ``-m``/``-c`` payloads.
_PYTHON_VALUE_FLAGS = frozenset({"-m", "-c", "-W", "-X", "--check-hash-based-pycs"})

#: Shells that execute a quoted string; we re-parse that string instead of ignoring it.
_SHELL_WRAPPERS = frozenset({"powershell", "pwsh", "cmd", "bash", "sh", "zsh", "dash", "fish", "ksh", "wsl"})

#: Container front-ends: the real command may sit behind ``exec``/``run``.
_CONTAINER_TOOLS = frozenset({"docker", "docker-compose", "podman", "podman-compose"})
_CONTAINER_VALUE_FLAGS = frozenset(
    {
        "-e",
        "--env",
        "-u",
        "--user",
        "-w",
        "--workdir",
        "--index",
        "--env-file",
        "-v",
        "--volume",
        "--name",
        "--network",
        "--entrypoint",
        "-p",
        "--publish",
        "-f",
        "--file",
        "--profile",
        "--project-name",
        "--project-directory",
        "--ansi",
        "--progress",
        "--pull",
    }
)
_CONTAINER_UPLOAD_SUBCOMMANDS = frozenset({"exec", "run"})

#: A wrapper inside a wrapper is still a wrapper, but the recursion must terminate.
_MAX_DEPTH = 4


def _emit(payload: dict[str, object]) -> None:
    """Write the permission decision as ASCII-safe JSON (Windows-safe)."""
    sys.stdout.write(json.dumps(payload, ensure_ascii=True, separators=(",", ":")))
    sys.stdout.flush()


def _read_stdin_json() -> dict[str, object] | None:
    """Parse the hook stdin payload; ``None`` means absent or unreadable."""
    try:
        raw = sys.stdin.read()
    except Exception:  # noqa: BLE001  # unreadable stdin must not brick every shell command
        return None
    if not raw or not raw.strip():
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def _tokenize(command: str) -> list[list[str]]:
    """Split the command into statements of tokens, honouring quotes.

    Returns one list per statement. Separators (``&&``, ``||``, ``|``, ``;``, newline) inside
    a quoted string are data (``psql -c "select 1; select 2"`` stays ONE statement); quotes are
    stripped from the token text so a wrapper payload can be re-parsed later.
    """
    segments: list[list[str]] = [[]]
    token: list[str] = []
    quote = ""
    index = 0
    while index < len(command):
        index, quote = _step(command, index, quote, token, segments)
    _flush(segments, token)
    return [segment for segment in segments if segment]


def _flush(segments: list[list[str]], token: list[str]) -> None:
    """Move the accumulated token into the current statement."""
    if token:
        segments[-1].append("".join(token))
        token.clear()


def _step(
    command: str,
    index: int,
    quote: str,
    token: list[str],
    segments: list[list[str]],
) -> tuple[int, str]:
    """Consume one character; return the next index and the still-open quote (if any)."""
    char = command[index]
    index += 1
    if quote:
        if char == quote:
            return index, ""
        if char == "\\" and quote == '"' and index < len(command):
            token.append(command[index])
            return index + 1, quote
        token.append(char)
        return index, quote
    if char in _QUOTES:
        return index, char
    if char.isspace():
        _flush(segments, token)
        return index, ""
    if char in _SEPARATORS:
        _flush(segments, token)
        if char in "&|" and index < len(command) and command[index] == char:
            index += 1
        segments.append([])
        return index, ""
    if char == "\\" and index < len(command):
        following = command[index]
        if following != "\n":
            token.append(following)
        return index + 1, ""
    token.append(char)
    return index, ""


def _basename(word: str) -> str:
    """Command name without directory, quotes, group punctuation or ``.exe`` suffix."""
    name = re.split(r"[\\/]", word.strip("$(){}\"'"))[-1].lower()
    return name.removesuffix(".exe")


def _strip_prefixes(tokens: list[str]) -> list[str]:
    """Drop environment assignments and wrapper commands that precede the executed head."""
    index = 0
    while index < len(tokens):
        next_index = _skip_prefix(tokens, index)
        if next_index == index:
            break
        index = next_index
    return tokens[index:]


_SUDO_VALUE_FLAGS = frozenset({"-u", "--user", "-g", "--group", "-p", "--prompt", "-C", "--close-from"})
_TIMEOUT_VALUE_FLAGS = frozenset({"-s", "--signal", "-k", "--kill-after"})


def _skip_value_flags(tokens: list[str], index: int, value_flags: frozenset[str]) -> int:
    """Skip ``-flag`` tokens, consuming the next token for flags that take a value."""
    while index < len(tokens) and tokens[index].startswith("-"):
        flag = tokens[index]
        index += 1
        if "=" not in flag and flag in value_flags and index < len(tokens):
            index += 1
    return index


def _skip_sudo(tokens: list[str], index: int) -> int:
    return _skip_value_flags(tokens, index, _SUDO_VALUE_FLAGS)


def _skip_env(tokens: list[str], index: int) -> int:
    while index < len(tokens) and (_ASSIGNMENT.match(tokens[index]) or tokens[index].startswith("-")):
        index += 1
    return index


def _skip_timeout(tokens: list[str], index: int) -> int:
    index = _skip_value_flags(tokens, index, _TIMEOUT_VALUE_FLAGS)
    return index + 1 if index < len(tokens) else index  # the duration


def _skip_nice(tokens: list[str], index: int) -> int:
    return index + 2 if index < len(tokens) and tokens[index] == "-n" else index


def _skip_launcher(tokens: list[str], index: int) -> int:
    index = _skip_value_flags(tokens, index, _LAUNCHER_VALUE_FLAGS)
    if index < len(tokens) and tokens[index].lower() == "run":
        index = _skip_value_flags(tokens, index + 1, _LAUNCHER_VALUE_FLAGS)
    return index


def _skip_python(tokens: list[str], index: int) -> int:
    while index < len(tokens) and tokens[index].startswith("-"):
        flag = tokens[index]
        index += 1
        if flag in _PYTHON_VALUE_FLAGS and index < len(tokens):
            index += 1
    return index


_PREFIX_SKIPPERS: dict[str, Callable[[list[str], int], int]] = {
    "sudo": _skip_sudo,
    "doas": _skip_sudo,
    "env": _skip_env,
    "timeout": _skip_timeout,
    "nice": _skip_nice,
}


def _skip_prefix(tokens: list[str], index: int) -> int:
    """Index after one prefix at ``index``; equal to ``index`` when it is already the head."""
    raw = tokens[index]
    name = _basename(raw)
    if _ASSIGNMENT.match(raw):
        return index + 1
    skipper = _PREFIX_SKIPPERS.get(name)
    if skipper is not None:
        return skipper(tokens, index + 1)
    if name in _SIMPLE_PREFIXES:
        return index + 1
    if name in _LAUNCHERS:
        return _skip_launcher(tokens, index + 1)
    if _PYTHON.match(raw):
        return _skip_python(tokens, index + 1)
    return index


def _first_flag(tail: list[str], flags: frozenset[str]) -> int | None:
    """Position of the first token (case-insensitive) that is one of ``flags``."""
    for position, token in enumerate(tail):
        if token.lower() in flags:
            return position
    return None


def _powershell_payload(tail: list[str]) -> list[str] | None:
    position = _first_flag(tail, frozenset({"-command", "-c", "/command"}))
    return None if position is None else (tail[position + 1 :] or None)


def _cmd_payload(tail: list[str]) -> list[str] | None:
    position = _first_flag(tail, frozenset({"/c", "/k"}))
    return None if position is None else (tail[position + 1 :] or None)


def _wsl_payload(tail: list[str]) -> list[str] | None:
    index = _skip_value_flags(
        tail,
        0,
        frozenset({"-u", "--user", "-d", "--distribution", "--cd", "--shell-type"}),
    )
    return tail[index:] or None


def _posix_payload(tail: list[str]) -> list[str] | None:
    for position, word in enumerate(tail):
        if word == "--command" or re.fullmatch(r"-[a-z]*c[a-z]*", word.lower()):
            return tail[position + 1 :] or None
    return None


def _payload_tokens(name: str, tail: list[str]) -> list[str] | None:
    """The command a shell wrapper executes, or ``None`` when it runs a file instead."""
    if name in {"powershell", "pwsh"}:
        return _powershell_payload(tail)
    if name == "cmd":
        return _cmd_payload(tail)
    if name == "wsl":
        return _wsl_payload(tail)
    return _posix_payload(tail)


def _skip_flags(tokens: list[str]) -> int:
    """Index of the first non-flag token, skipping values of flags that consume them."""
    return _skip_value_flags(tokens, 0, _CONTAINER_VALUE_FLAGS)


def _container_command(tokens: list[str]) -> list[str] | None:
    """The command inside ``docker exec/run`` (and ``compose exec/run``), if any."""
    rest = tokens[1:]
    if rest and rest[0].lower() == "compose":
        rest = rest[1:]
        rest = rest[_skip_flags(rest) :]
    position = _skip_flags(rest)
    if position >= len(rest):
        return None
    subcommand = rest[position].lower()
    if subcommand not in _CONTAINER_UPLOAD_SUBCOMMANDS:
        return None
    tail = rest[position + 1 :]
    start = _skip_flags(tail)
    if start >= len(tail):
        return None
    # The first non-flag token is the container (``exec``) or the image (``run``).
    return tail[start + 1 :] or None


def _heads(tokens: list[str], *, depth: int = 0) -> list[str]:
    """Executed heads of one statement, including the command a wrapper/container runs."""
    rest = _strip_prefixes(tokens)
    if not rest:
        return []
    name = _basename(rest[0])
    if depth >= _MAX_DEPTH:
        return [name]
    if name in _SHELL_WRAPPERS:
        payload = _payload_tokens(name, rest[1:])
        if not payload:
            return [name]
        embedded = " ".join(payload)
        nested: list[str] = []
        for segment in _tokenize(embedded):
            nested.extend(_heads(segment, depth=depth + 1))
        return [name, *nested]
    if name in _CONTAINER_TOOLS:
        inner = _container_command(rest)
        if not inner:
            return [name]
        return [name, *_heads(inner, depth=depth + 1)]
    return [name]


def _all_heads(command: str) -> list[str]:
    """Every executed head in the command string, in order (nested wrappers included)."""
    heads: list[str] = []
    for segment in _tokenize(command):
        heads.extend(_heads(segment))
    return heads


def invoked_db_tools(command: str) -> tuple[str, ...]:
    """Every DB tool invoked at an executed head, without duplicates.

    Head-only is the point: ``Get-Content alembic.ini`` and ``rg "psql"`` mention the word
    without running anything, while ``bash -c "alembic …"`` and ``docker compose exec … psql``
    do run it.
    """
    found: list[str] = []
    for head in _all_heads(command):
        if head in DB_TOOLS and head not in found:
            found.append(head)
    return tuple(found)


def _runs_guard(command: str) -> bool:
    """True when the guard script is executed before any DB tool.

    ``_strip_prefixes`` skips the interpreter, so a guard invoked as
    ``uv run python scripts/db_target_guard.py`` presents the script itself as the head of
    its statement. That is exactly the shape we require — and ``rg db_target_guard.py``
    does not have it, because the script is then an argument of ``rg``.
    """
    for head in _all_heads(command):
        if head == GUARD_SCRIPT:
            return True
        if head in DB_TOOLS:
            return False
    return False


def declared_target(command: str) -> tuple[str, str]:
    """Return the ``(port, database)`` the command *declares* inline (``""`` when absent)."""
    port = ""
    database = ""
    for match in _INLINE_ASSIGN.finditer(command):
        key = match.group(1).upper()
        value = match.group(2).strip().strip("\"'")
        if key == "POSTGRES_PORT":
            port = value
        else:
            database = value
    return port, database


def decide(command: str) -> str | None:
    """Return a deny detail for a DB-mutating command, or ``None`` to allow.

    Order is the contract: no DB tool, no opinion (a read-only ``rg "truncate"`` is not DB
    access); then irreversible SQL (no target makes it acceptable); then the guard; then the
    declared target.
    """
    tools = invoked_db_tools(command)
    if not tools:
        return None

    if _IRREVERSIBLE_SQL.search(command):
        return (
            "DDL-операция DROP/TRUNCATE запрещена агенту на любой базе — даже за "
            "scripts/db_target_guard.py. Это необратимо и не входит в допустимый контур агента (020)."
        )

    tool = tools[0]
    if not _runs_guard(command):
        return (
            f"`{tool}` без проверки цели. Запусти в одном вызове: "
            f"`uv run python scripts/db_target_guard.py && …` — guard откажет, если цель "
            f"не одноразовая (127.0.0.1:{DISPOSABLE_PORT}, POSTGRES_DB=*{DISPOSABLE_DB_SUFFIX})."
        )

    port, database = declared_target(command)
    if port and port != DISPOSABLE_PORT:
        return (
            f"Команда объявляет POSTGRES_PORT={port}, а одноразовый контур — {DISPOSABLE_PORT}. "
            "Guard всё равно откажет — исправь порт до запуска."
        )
    if database and not database.lower().endswith(DISPOSABLE_DB_SUFFIX):
        return (
            f"Команда объявляет POSTGRES_DB={database}, а одноразовая база должна "
            f"заканчиваться на {DISPOSABLE_DB_SUFFIX}. Guard всё равно откажет."
        )
    return None


def main() -> None:
    """Block DB mutation outside the disposable contour; always emit a permission decision."""
    payload = _read_stdin_json()
    if payload is None:
        with contextlib.suppress(Exception):
            audit_chain.append_event("shell_db_guard_stdin_unavailable")
        _emit({"permission": "allow"})
        return

    command = str(payload.get("command") or "")
    try:
        detail = decide(command)
    except Exception as exc:  # noqa: BLE001  # a crash must not brick the IDE (owner rule)
        _emit({"permission": "allow", "agent_message": f"db-write-guard упал ({type(exc).__name__})."})
        return

    if detail is None:
        _emit({"permission": "allow"})
        return

    reason = "irreversible_sql" if _IRREVERSIBLE_SQL.search(command) else "db_mutation_outside_disposable"
    with contextlib.suppress(Exception):
        audit_chain.append_event("shell_db_guard_denied", {"reason": reason})
    _emit(
        {
            "permission": "deny",
            "agent_message": detail,
            "user_message": "Команда заблокирована: изменение базы вне одноразового контура.",
        }
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001  # top-level guard: valid JSON beats a crash
        _emit(
            {
                "permission": "allow",
                "agent_message": f"db-write-guard упал на старте ({type(exc).__name__}) — команда пропущена.",
            }
        )
