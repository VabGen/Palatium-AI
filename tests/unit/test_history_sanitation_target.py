"""Before the first ``DELETE`` the run says *where* it is about to delete.

Why this exists: the audit event of SPEC-003 carries numbers only, and the JSON report is the
same for a disposable database and for production. Without a target line in ``stderr`` an
operator cannot answer «which database did this run clean?» from the run log — and the wrong
``POSTGRES_*`` in the environment is exactly the mistake that costs real dialog history.

The line must not carry the password, and it must be printed **before** the engine is built:
if the host is wrong, the connection fails, and the failure message alone does not say where
the script was aiming.
"""

from __future__ import annotations

import argparse
import importlib.util
import sys

from pathlib import Path
from typing import Any

import pytest

from palatium_ai.core.config.database import DatabaseConfig

REPO_ROOT = Path(__file__).resolve().parents[2]
_CLI = REPO_ROOT / "scripts" / "clean_thread_history.py"
_CLI_MODULE = "clean_thread_history_target_under_test"

_PASSWORD = "sup3r-s3cret-do-not-print"


def _cli_module() -> Any:
    """Import the CLI as a module (it is not a package) without running ``main``."""
    if _CLI_MODULE in sys.modules:
        return sys.modules[_CLI_MODULE]
    spec = importlib.util.spec_from_file_location(_CLI_MODULE, _CLI)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[_CLI_MODULE] = module
    spec.loader.exec_module(module)
    return module


def _db(**overrides: Any) -> DatabaseConfig:
    values: dict[str, Any] = {
        "host": "db.internal.example",
        "port": 5434,
        "user": "palatium_ops",
        "password": _PASSWORD,
        "db": "palatium_prod",
        "db_schema": "palatium_ai",
    }
    values.update(overrides)
    return DatabaseConfig(**values)


def test_the_target_label_names_host_port_database_and_schema() -> None:
    """Four facts that together identify a dataset; any one missing makes «which DB?» unanswerable."""
    label = _cli_module()._target_label(_db())

    assert "db.internal.example" in label
    assert "5434" in label
    assert "palatium_prod" in label
    assert "palatium_ai" in label


def test_the_target_label_never_contains_the_password() -> None:
    """The label is built from fields other than ``password`` — not by redacting it afterwards."""
    label = _cli_module()._target_label(_db())

    assert _PASSWORD not in label
    assert "***" not in label  # no redacted-with-stars DSN either: the secret is never touched


@pytest.mark.asyncio()
async def test_the_target_is_printed_before_the_engine_is_built(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A wrong host fails the connection; the message must still say which host was meant.

    The factory is replaced with a failure on purpose: if the target were printed after the
    engine (or after the scan), this test would see no target line at all.
    """
    cli = _cli_module()
    registry = tmp_path / "empty.json"
    registry.write_text('{"entries": []}', encoding="utf-8")

    settings = argparse.Namespace(db=_db())

    def _factory_that_never_connects(_settings: object) -> Any:
        raise OSError("connection refused")

    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(cli, "create_session_factory", _factory_that_never_connects)

    exit_code = await cli._run(argparse.Namespace(registry=registry, dry_run=True))

    err = capsys.readouterr().err
    assert exit_code == cli.EXIT_RUNTIME_ERROR
    assert "цель — palatium_ops@db.internal.example:5434/palatium_prod (schema=palatium_ai)" in err
    assert _PASSWORD not in err


def test_the_label_is_stable_under_a_non_default_schema() -> None:
    """Schema is part of the dataset identity: two schemas on one database are two datasets."""
    cli = _cli_module()

    assert cli._target_label(_db(db_schema="sanitation_drill")) != cli._target_label(_db())
    assert "schema=sanitation_drill" in cli._target_label(_db(db_schema="sanitation_drill"))


def test_the_engine_factory_is_not_called_with_the_secret_in_the_label() -> None:
    """Guard against «just print the DSN»: ``psycopg_dsn`` contains the password by design."""
    db = _db()

    assert _PASSWORD in db.psycopg_dsn  # the DSN does carry it — which is why the label is not the DSN
    assert _PASSWORD not in _cli_module()._target_label(db)
