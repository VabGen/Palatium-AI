# tests/unit/test_db_write_guard_hook.py

"""Behaviour of ``.cursor/hooks/db-write-guard.py`` (the second shell layer, 020/040).

Two things are pinned here and nowhere else:

* the decision matrix — guard required, order matters, irreversible SQL never unlocked,
  a declared non-disposable target refused, and *mentions* of a tool or of the guard path
  not mistaken for an invocation;
* the permission contract — every path prints exactly one JSON object with snake_case keys,
  and unreadable stdin emits ``allow`` (a guard must not brick the IDE).

The hook file has a dash in its name, so it is loaded by path rather than imported.
"""

from __future__ import annotations

import ast
import importlib.util
import io
import json
import sys

from pathlib import Path
from types import ModuleType

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_HOOK = _ROOT / ".cursor" / "hooks" / "db-write-guard.py"
_GUARD = "uv run python scripts/db_target_guard.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("db_write_guard_hook", _HOOK)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


hook = _load()


@pytest.mark.parametrize(
    "command,expected_tools",
    (
        ("uv run alembic upgrade head", ("alembic",)),
        ("alembic upgrade head", ("alembic",)),
        ("uv run --no-project alembic downgrade -1", ("alembic",)),
        ('psql -c "select 1"', ("psql",)),
        (f'{_GUARD} && psql -c "select 1"', ("psql",)),
        ("createdb palatium_disposable", ("createdb",)),
        ('powershell -Command "uv run alembic upgrade head"', ("alembic",)),
        ('pwsh -NoProfile -c "alembic downgrade -1"', ("alembic",)),
        ("bash -c \"psql -c 'select 1'\"", ("psql",)),
        ('cmd /c "alembic upgrade head"', ("alembic",)),
        ('docker compose exec postgres psql -c "select 1"', ("psql",)),
        ("docker exec -it pg psql", ("psql",)),
        ("sudo -u postgres psql", ("psql",)),
        ("env POSTGRES_PORT=55432 psql", ("psql",)),
        ("timeout 5 psql", ("psql",)),
        ("(cd scripts && alembic upgrade head)", ("alembic",)),
        ("$(psql -c 'select 1')", ("psql",)),
    ),
)
def test_invoked_tools_are_read_from_the_head(command: str, expected_tools: tuple[str, ...]) -> None:
    assert hook.invoked_db_tools(command) == expected_tools


@pytest.mark.parametrize(
    "command",
    (
        "Get-Content alembic/versions/x.py",
        'rg "psql|truncate" docs',
        "uv run pytest tests/integration/test_migrations.py",
        "Get-Content .cursor/hooks/db-write-guard.py",
        "python -m alembic_env_probe",
        "git log --oneline -- alembic/",
        "grep -rn alembic .",
        "rg alembic",
        'git commit -m "psql fix"',
        'echo "TRUNCATE everything"',
        "ls -la alembic",
        "uv run alembic_version_probe",
    ),
)
def test_a_mention_is_not_an_invocation(command: str) -> None:
    """The matcher is deliberately wide; the decision must not be."""
    assert hook.invoked_db_tools(command) == ()
    assert hook.decide(command) is None


@pytest.mark.parametrize(
    "command",
    (
        "uv run alembic upgrade head",
        "alembic downgrade -1",
        "psql -h 127.0.0.1 -p 5434 -U palatium -c 'select 1'",
        "createdb some_db",
        "uv run alembic upgrade head && uv run python scripts/db_target_guard.py",
        'powershell -Command "uv run alembic upgrade head"',
        "bash -c \"psql -c 'select 1'\"",
        'docker compose exec postgres psql -c "select 1"',
        "bash -c \"psql -c 'select 1' && uv run python scripts/db_target_guard.py\"",
    ),
)
def test_db_tool_without_a_preceding_guard_is_denied(command: str) -> None:
    detail = hook.decide(command)
    assert detail is not None
    assert "db_target_guard.py" in detail


def test_guarded_db_tool_is_allowed() -> None:
    assert hook.decide(f"{_GUARD} && uv run alembic upgrade head") is None
    assert hook.decide(f'{_GUARD} && psql -c "select 1"') is None
    # The guard inside the wrapper counts: the shell runs both statements in order.
    assert hook.decide("bash -c \"uv run python scripts/db_target_guard.py && psql -c 'select 1'\"") is None


def test_the_numeric_truncate_function_is_not_ddl() -> None:
    """``truncate(1.2)`` is a number function; only the statement is irreversible."""
    assert hook.decide(f'{_GUARD} && psql -c "select truncate(1.2)"') is None


def test_naming_the_guard_path_is_not_running_it() -> None:
    """``rg db_target_guard.py`` must not unlock a psql call that follows it."""
    assert hook.decide('rg db_target_guard.py && psql -c "select 1"') is not None


@pytest.mark.parametrize(
    "sql",
    (
        "DROP TABLE attachments",
        "drop database palatium",
        "TRUNCATE memory.entries",
        "DROP SCHEMA palatium CASCADE",
    ),
)
def test_irreversible_sql_is_denied_even_behind_the_guard(sql: str) -> None:
    command = f'{_GUARD} && psql -c "{sql}"'
    detail = hook.decide(command)
    assert detail is not None
    assert "DROP/TRUNCATE" in detail


@pytest.mark.parametrize(
    "command",
    (
        f'POSTGRES_PORT=5434 {_GUARD} && psql -c "select 1"',
        f"$env:POSTGRES_PORT='5434'; {_GUARD} && psql -c \"select 1\"",
        f'POSTGRES_DB=palatium {_GUARD} && psql -c "select 1"',
    ),
)
def test_declared_non_disposable_target_is_denied(command: str) -> None:
    assert hook.decide(command) is not None


def test_declared_disposable_target_is_allowed() -> None:
    command = f"$env:POSTGRES_PORT='55432'; $env:POSTGRES_DB='palatium_disposable'; {_GUARD} && psql -c 'select 1'"
    assert hook.decide(command) is None


def _run_main(monkeypatch: pytest.MonkeyPatch, stdin_text: str) -> tuple[int, dict[str, object]]:
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin_text))
    captured = io.StringIO()
    monkeypatch.setattr(sys, "stdout", captured)
    hook.main()
    payload = json.loads(captured.getvalue())
    assert isinstance(payload, dict)
    return 0, payload


def test_main_prints_one_json_object_with_snake_case_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    _, payload = _run_main(
        monkeypatch,
        json.dumps({"hook_event_name": "beforeShellExecution", "command": "uv run alembic upgrade head"}),
    )
    assert payload["permission"] == "deny"
    assert all(key == key.lower() and "-" not in key for key in payload)


def test_main_allows_when_stdin_is_unreadable(monkeypatch: pytest.MonkeyPatch) -> None:
    """Owner rule: a crash or unparsable payload must not block every shell command."""
    _, payload = _run_main(monkeypatch, "{not json")
    assert payload["permission"] == "allow"


def test_the_command_text_never_rides_in_the_decision(monkeypatch: pytest.MonkeyPatch) -> None:
    """A DSN with a password is untrusted data: the deny message names the rule, not the text."""
    secret = "postgresql://user:hunter2@127.0.0.1:5434/postgres"
    _, payload = _run_main(
        monkeypatch,
        json.dumps({"hook_event_name": "beforeShellExecution", "command": f"psql {secret} -c 'select 1'"}),
    )
    assert payload["permission"] == "deny"
    assert "hunter2" not in json.dumps(payload)


def test_hook_is_registered_fail_closed_in_hooks_json() -> None:
    config = json.loads((_ROOT / ".cursor" / "hooks.json").read_text(encoding="utf-8"))
    entries = [entry for entry in config["hooks"]["beforeShellExecution"] if entry["command"].endswith("db-write-guard.py")]
    assert len(entries) == 1
    assert entries[0]["failClosed"] is True
    assert "alembic" in entries[0]["matcher"]


def test_hook_does_not_import_the_product_package() -> None:
    """Hooks run with ``uv run --no-project``; a product import would fail at runtime."""
    tree = ast.parse(_HOOK.read_text(encoding="utf-8"))
    imported = {
        node.module.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0
    }
    assert "palatium_ai" not in imported
