# tests/unit/test_db_target_guard.py

"""The agent-session DB guard is fail-closed and has no env bypass (020 / 075).

An agent that runs ``alembic upgrade head`` without naming a target inherits
``env/.env`` and reaches the working database. The guard must refuse that *before* any
connection, and must not offer a switch an agent could flip on its own.

The address check alone is not enough: another cluster (or the default ``postgres``
database of a throwaway container) can sit on the same loopback port. The disposable
database-name marker and the server-label matcher are the second half.
"""

from __future__ import annotations

import pytest

from scripts.db_target_guard import (
    DISPOSABLE_DB_SUFFIX,
    DISPOSABLE_HOST,
    DISPOSABLE_LABEL,
    DISPOSABLE_PORT,
    SharedDatabaseTargetError,
    is_disposable_database_name,
    is_disposable_server_label,
    main,
    require_disposable_target,
)

_DISPOSABLE = {
    "POSTGRES_HOST": DISPOSABLE_HOST,
    "POSTGRES_PORT": str(DISPOSABLE_PORT),
    "POSTGRES_DB": "palatium_disposable",
}


def test_the_disposable_target_passes() -> None:
    assert require_disposable_target(_DISPOSABLE) == f"{DISPOSABLE_HOST}:{DISPOSABLE_PORT}"


@pytest.mark.parametrize(
    "env",
    (
        {},
        {"POSTGRES_HOST": DISPOSABLE_HOST},
        {"POSTGRES_PORT": str(DISPOSABLE_PORT)},
        # The compose stack maps the working database to 5434 on loopback: the host
        # alone is not enough to make a target disposable.
        {"POSTGRES_HOST": DISPOSABLE_HOST, "POSTGRES_PORT": "5434", "POSTGRES_DB": "palatium_disposable"},
        {"POSTGRES_HOST": "db.internal", "POSTGRES_PORT": str(DISPOSABLE_PORT), "POSTGRES_DB": "palatium_disposable"},
        {"POSTGRES_HOST": "localhost", "POSTGRES_PORT": str(DISPOSABLE_PORT), "POSTGRES_DB": "palatium_disposable"},
        {"POSTGRES_HOST": DISPOSABLE_HOST, "POSTGRES_PORT": "55433", "POSTGRES_DB": "palatium_disposable"},
    ),
)
def test_anything_else_is_refused(env: dict[str, str]) -> None:
    with pytest.raises(SharedDatabaseTargetError):
        require_disposable_target(env)


@pytest.mark.parametrize("db_name", ("postgres", "palatium", "palatium_test", "disposable", "", "palatium_disposable_prod"))
def test_the_right_port_without_the_database_marker_is_refused(db_name: str) -> None:
    """The marker is a suffix: a production name that merely mentions it must not pass."""
    env = {"POSTGRES_HOST": DISPOSABLE_HOST, "POSTGRES_PORT": str(DISPOSABLE_PORT), "POSTGRES_DB": db_name}

    with pytest.raises(SharedDatabaseTargetError) as caught:
        require_disposable_target(env)

    assert caught.value.reason == "database_name"
    assert caught.value.db_name == db_name


def test_the_database_marker_is_a_case_insensitive_suffix() -> None:
    assert is_disposable_database_name("palatium_disposable")
    assert is_disposable_database_name("PALATIUM_DISPOSABLE")
    assert not is_disposable_database_name("palatium_disposable_prod")
    assert not is_disposable_database_name("postgres")


def test_the_server_label_is_an_exact_match() -> None:
    """The label is a claim about the whole cluster; a near-match must not unlock it."""
    assert is_disposable_server_label(DISPOSABLE_LABEL)
    assert is_disposable_server_label(f"  {DISPOSABLE_LABEL.upper()}  ")
    assert not is_disposable_server_label(f"{DISPOSABLE_LABEL}-prod")
    assert not is_disposable_server_label("palatium")
    assert not is_disposable_server_label(None)


def test_there_is_no_environment_bypass() -> None:
    """A boolean an agent could export must not unlock the working database."""
    for name in ("PALATIUM_ALLOW_SHARED_DB", "PALATIUM_ALLOW_NON_DISPOSABLE_DB", "FORCE", "CI"):
        with pytest.raises(SharedDatabaseTargetError):
            require_disposable_target(
                {
                    "POSTGRES_HOST": "db.internal",
                    "POSTGRES_PORT": "5432",
                    "POSTGRES_DB": "palatium_disposable",
                    name: "1",
                }
            )


def test_the_cli_exits_non_zero_without_connecting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("POSTGRES_HOST", raising=False)
    monkeypatch.delenv("POSTGRES_PORT", raising=False)
    monkeypatch.delenv("POSTGRES_DB", raising=False)

    assert main([]) == 2


def test_the_cli_exits_zero_for_the_disposable_target(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POSTGRES_HOST", DISPOSABLE_HOST)
    monkeypatch.setenv("POSTGRES_PORT", str(DISPOSABLE_PORT))
    monkeypatch.setenv("POSTGRES_DB", f"palatium{DISPOSABLE_DB_SUFFIX}")

    assert main([]) == 0
