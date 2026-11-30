# tests/unit/test_audit_harness_safe_url.py

"""S-01: the audit harness must never echo a connection secret into its artefacts.

``scripts/audit_harness.py`` writes ``Source.detail`` into the JSON layer and the tracked
markdown report. A DSN with a password in a committed report is a credential leak that no
rotation fixes, so the harness is held to three rules: connection targets come from the
environment, every rendered target is reduced to scheme/host/port/path, and Postgres is
opened read-only (the audit measures, it never mutates the platform tables).
"""

from __future__ import annotations

import importlib.util
import sys

from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "audit_harness.py"
_SECRET = "s3cr3t-pass"


def _load() -> ModuleType:
    """Load the untracked script by path (``scripts`` is not a package)."""
    spec = importlib.util.spec_from_file_location("audit_harness_safe_url_under_test", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


audit = _load()


def test_safe_url_drops_userinfo_query_and_fragment() -> None:
    """Only scheme/host/port/path survive: a masked secret is still a secret to lose."""
    url = f"postgresql://auditor:{_SECRET}@db.internal:5432/palatium?password={_SECRET}#frag"

    assert audit._safe_url(url) == "postgresql://db.internal:5432/palatium"


def test_safe_url_keeps_a_target_without_secrets_intact() -> None:
    assert audit._safe_url("redis://cache.internal:6379/0") == "redis://cache.internal:6379/0"
    assert audit._safe_url(None) == ""


def test_safe_exc_detail_removes_the_target_and_generic_userinfo() -> None:
    """Provider errors are not ours to trust: psycopg/redis echo the connection string."""
    dsn = f"postgresql://auditor:{_SECRET}@db.internal:5432/palatium"
    exc = RuntimeError(f"connection to {dsn} failed")

    detail = audit._safe_exc_detail(exc, target=dsn)

    assert _SECRET not in detail
    # The host stays: it is what the operator needs; the credential is what must go.
    assert "db.internal:5432/palatium" in detail
    assert detail.startswith("RuntimeError:")


def _postgres_dsn() -> str:
    return f"postgresql://auditor:{_SECRET}@127.0.0.1:1/palatium"


def test_failed_postgres_connection_does_not_put_the_dsn_in_source_detail() -> None:
    """Unreachable host is the common case; the detail still lands in a committed report."""
    facts, source = audit.read_postgres(_postgres_dsn(), 10)

    assert facts == {}
    assert source.status == "source_unavailable"
    assert _SECRET not in source.detail
    assert "127.0.0.1:1" in source.detail


def test_read_postgres_opens_the_connection_read_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """A measuring tool gets no write capability, not even by accident."""
    captured: dict[str, object] = {}

    class _Cursor:
        def __enter__(self) -> _Cursor:
            return self

        def __exit__(self, *_exc: object) -> None:
            return None

        def execute(self, _query: str) -> None:
            return None

        def fetchone(self) -> tuple[int]:
            return (0,)

    class _Conn:
        read_only = False

        def __enter__(self) -> _Conn:
            return self

        def __exit__(self, *_exc: object) -> None:
            return None

        def cursor(self) -> _Cursor:
            return _Cursor()

    fake_psycopg = ModuleType("psycopg")

    def _connect(*args: object, **kwargs: object) -> _Conn:
        captured["args"] = args
        captured["kwargs"] = kwargs
        conn = _Conn()
        captured["conn"] = conn
        return conn

    fake_psycopg.connect = _connect  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "psycopg", fake_psycopg)
    monkeypatch.setattr(audit, "_scratchpad_facts", lambda _cur: {})
    monkeypatch.setattr(audit, "_load_checkpoints", lambda _dsn, _limit: ([], "stub"))

    audit.read_postgres(_postgres_dsn(), 10)

    assert captured["kwargs"] == {"connect_timeout": 10}
    assert captured["conn"].read_only is True


def test_checkpoint_decoder_receives_a_read_only_conninfo(monkeypatch: pytest.MonkeyPatch) -> None:
    """``PostgresSaver`` bypasses ``conn.read_only``; the DSN itself must carry the flag."""
    received: dict[str, str] = {}

    class _Saver:
        def __enter__(self) -> _Saver:
            return self

        def __exit__(self, *_exc: object) -> None:
            return None

        def list(self, _config: object, *, limit: int) -> tuple[object, ...]:
            return ()

    def _from_conn_string(conninfo: str) -> _Saver:
        received["conninfo"] = conninfo
        return _Saver()

    import langgraph.checkpoint.postgres as checkpoint_pg

    monkeypatch.setattr(checkpoint_pg.PostgresSaver, "from_conn_string", _from_conn_string)

    _rows, note = audit._load_checkpoints(_postgres_dsn(), 5)

    assert note == "decoded=0"
    assert "default_transaction_read_only=on" in received["conninfo"]


def test_report_markdown_never_contains_the_dsn(tmp_path: Path) -> None:
    """The tracked artefact is the leak surface: the whole run must be secret-free."""
    log = tmp_path / "api.log"
    log.write_text(
        "2026-11-21T10:00:00+00:00 [info     ] memory_extract.skipped reason=task_kind:social\n",
        encoding="utf-8",
    )
    out_md = tmp_path / "report.md"

    code = audit.main(
        [
            "--from-file",
            str(log),
            "--pg-dsn",
            _postgres_dsn(),
            "--out-md",
            str(out_md),
            "--quiet",
        ],
    )

    assert code == 0
    report = out_md.read_text(encoding="utf-8")
    assert _SECRET not in report
    assert "127.0.0.1:1" in report
