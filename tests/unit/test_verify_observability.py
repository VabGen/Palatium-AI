"""Pre-flight for the observability profile: env shape and the compose contract.

``scripts/verify_observability.py`` is loaded as the file it is (``scripts/`` is not an
importable package) so the test and the operator run the same code. The regression this
guards is SPEC-006 §1: a healthy ClickHouse plus a ``CLICKHOUSE_URL`` without credentials,
which made ``langfuse-web`` crash-loop while every healthcheck stayed green.
"""

from __future__ import annotations

import importlib.util
import sys

from pathlib import Path
from types import ModuleType

import pytest

from tests.support.invariants import REPO_ROOT

_SCRIPT = REPO_ROOT / "scripts" / "verify_observability.py"

# One complete, valid local configuration. The secret is synthetic and URL-safe on purpose:
# a value that needs percent-encoding is exactly what the checker must reject.
_VALID_SECRET = "ch_local_0123456789abcdef"
_VALID_ENV = {
    "CLICKHOUSE_PASSWORD": _VALID_SECRET,
    "LANGFUSE_ENCRYPTION_KEY": "0123456789abcdef" * 4,
    "LANGFUSE_NEXTAUTH_SECRET": "nextauth-secret-0123456789abcdefgh",
    "LANGFUSE_SALT": "salt-0123456789abcdefghijklmnopq",
    "LANGFUSE_INIT_USER_PASSWORD": "local-admin-pass",
}


def _load_checker() -> ModuleType:
    spec = importlib.util.spec_from_file_location("verify_observability", _SCRIPT)
    assert spec is not None, f"cannot load {_SCRIPT}"
    assert spec.loader is not None, f"cannot load {_SCRIPT}"
    module = importlib.util.module_from_spec(spec)
    # ``dataclasses`` resolves the module through ``sys.modules`` while decorating.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


checker = _load_checker()


def _write_env(path: Path, values: dict[str, str]) -> Path:
    path.write_text("\n".join(f"{key}={value}" for key, value in values.items()) + "\n", encoding="utf-8")
    return path


def test_parse_env_file_drops_quotes_export_and_trailing_comments(tmp_path: Path) -> None:
    path = tmp_path / "sample.env"
    path.write_text(
        "# comment line\n"
        'export LANGFUSE_PUBLISH_PORT="3001"\n'
        "LANGFUSE_HOST=http://langfuse:3000\n"
        "CLICKHOUSE_DB=langfuse  # trailing note\n"
        "\n",
        encoding="utf-8",
    )
    values = checker.parse_env_file(path)
    assert values["LANGFUSE_PUBLISH_PORT"] == "3001"
    assert values["LANGFUSE_HOST"] == "http://langfuse:3000"
    assert values["CLICKHOUSE_DB"] == "langfuse"


@pytest.mark.parametrize(
    "secret",
    ("p@ssword0123456789", "password:0123456789", "with space 0123456789", "short-1", "", "ключ0123456789"),
)
def test_url_safe_rule_rejects_secrets_that_break_the_url(secret: str) -> None:
    assert checker._URL_SAFE_SECRET.match(secret) is None


def test_url_safe_rule_accepts_the_documented_alphabet() -> None:
    assert checker._URL_SAFE_SECRET.match(_VALID_SECRET) is not None


def test_complete_configuration_has_no_failures(tmp_path: Path) -> None:
    values = checker.parse_env_file(_write_env(tmp_path / "ok.env", _VALID_ENV))
    failures = [issue for issue in checker.check_env(values) if not issue.ok]
    assert failures == [], f"a complete local configuration must pass: {[issue.name for issue in failures]}"


def test_missing_key_is_reported_by_name(tmp_path: Path) -> None:
    partial = {key: value for key, value in _VALID_ENV.items() if key != "LANGFUSE_SALT"}
    values = checker.parse_env_file(_write_env(tmp_path / "partial.env", partial))
    failures = {issue.name for issue in checker.check_env(values) if not issue.ok}
    assert "env: LANGFUSE_SALT" in failures
    assert "env: LANGFUSE_SALT length" in failures


def test_unresolved_interpolation_is_rejected(tmp_path: Path) -> None:
    values = dict(_VALID_ENV, LANGFUSE_SALT="${SOME_OTHER_KEY}")
    parsed = checker.parse_env_file(_write_env(tmp_path / "interp.env", values))
    failures = {issue.name for issue in checker.check_env(parsed) if not issue.ok}
    assert "env: no unresolved ${VAR}" in failures


def test_shipped_compose_file_satisfies_the_contract() -> None:
    """The real file, not a fixture: this is what would regress in a later edit."""
    text = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    failures = [issue for issue in checker.check_compose_contract(text) if not issue.ok]
    assert failures == [], f"compose contract broken: {[issue.name for issue in failures]}"


@pytest.mark.parametrize(
    "compose_text",
    (
        # Before the fix: credentials only in separate CLICKHOUSE_* variables.
        'CLICKHOUSE_URL: "http://clickhouse:8123"\nCLICKHOUSE_MIGRATION_URL: "clickhouse://clickhouse:9000"\n'
        "hostname: clickhouse\n",
        # Credentials in the URL, but the migration URL lost them.
        'CLICKHOUSE_URL: "http://langfuse:${CLICKHOUSE_PASSWORD}@clickhouse:8123"\n'
        'CLICKHOUSE_MIGRATION_URL: "clickhouse://clickhouse:9000"\nhostname: clickhouse\n',
        # No explicit DNS name for the container Langfuse resolves.
        'CLICKHOUSE_URL: "http://langfuse:${CLICKHOUSE_PASSWORD}@clickhouse:8123"\n'
        'CLICKHOUSE_MIGRATION_URL: "clickhouse://langfuse:${CLICKHOUSE_PASSWORD}@clickhouse:9000"\n',
    ),
    ids=("no-creds-at-all", "migration-url-without-creds", "no-hostname"),
)
def test_compose_contract_catches_the_regressions(compose_text: str) -> None:
    failures = [issue for issue in checker.check_compose_contract(compose_text) if not issue.ok]
    assert failures, "each of these shapes broke tracing and must be refused"


def test_static_cli_exit_codes(tmp_path: Path) -> None:
    ok_env = _write_env(tmp_path / "ok.env", _VALID_ENV)
    assert checker.main(["--env-file", str(ok_env), "--static-only"]) == 0

    broken = dict(_VALID_ENV, CLICKHOUSE_PASSWORD="p@ssword0123456789")
    bad_env = _write_env(tmp_path / "bad.env", broken)
    assert checker.main(["--env-file", str(bad_env), "--static-only"]) == 1


def test_missing_env_file_is_a_failure_not_a_crash(tmp_path: Path) -> None:
    assert checker.main(["--env-file", str(tmp_path / "absent.env"), "--static-only"]) == 1


def test_static_output_never_prints_the_secret(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    broken = dict(_VALID_ENV, CLICKHOUSE_PASSWORD="p@ssword0123456789")
    env_path = _write_env(tmp_path / "leaky.env", broken)
    checker.main(["--env-file", str(env_path), "--static-only"])
    output = capsys.readouterr().out
    assert "p@ssword0123456789" not in output, "020: a failing check must not echo the credential"
    assert "p@…89" in output, "the masked shape stays visible so an obvious typo is recognisable"
