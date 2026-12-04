"""Unit tests for scripts/check_env_secrets.py (I1.2 / I1.3)."""

from __future__ import annotations

import importlib.util
import json
import sys

from pathlib import Path
from types import ModuleType

import pytest

_REPO = Path(__file__).resolve().parents[2]
_SCRIPT = _REPO / "scripts" / "check_env_secrets.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_env_secrets_under_test", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_env_secrets_under_test"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def gate() -> ModuleType:
    return _load()


def test_nonempty_secret_fails(gate: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("JWT_SECRET=super-secret-value\n", encoding="utf-8")
    failures = gate.check_env_file(path, root=tmp_path)
    assert failures
    assert "JWT_SECRET" in failures[0]
    assert "super-secret-value" not in failures[0]


def test_empty_secret_ok(gate: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text('JWT_SECRET=""\nOPENAI_API_KEY=\n', encoding="utf-8")
    assert gate.check_env_file(path, root=tmp_path) == []


def test_jwt_in_ordinary_key_fails(gate: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / ".env"
    token = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signaturepart"
    path.write_text(f"NOTES={token}\n", encoding="utf-8")
    failures = gate.check_env_file(path, root=tmp_path)
    assert failures
    assert "NOTES" in failures[0]
    assert token not in failures[0]


def test_userinfo_url_fails(gate: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("DATABASE_URL=https://user:pass@db.example/app\n", encoding="utf-8")
    failures = gate.check_env_file(path, root=tmp_path)
    assert failures
    assert "DATABASE_URL" in failures[0]
    assert "user:pass" not in failures[0]


def test_example_placeholder_ok(gate: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / ".env.prod.example"
    path.write_text(
        "JWT_SECRET=<jwt-hmac-secret>\nEDMS_USER_BEARER=\nOPENAI_API_KEY=changeme\n",
        encoding="utf-8",
    )
    assert gate.check_env_file(path, root=tmp_path) == []


def test_jwt_algorithm_exception_ok(gate: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("JWT_ALGORITHM=HS256\nJWT_SECRET=\n", encoding="utf-8")
    assert gate.check_env_file(path, root=tmp_path) == []


def test_baseline_allows_grandfathered(gate: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / "env" / ".env"
    env_file.parent.mkdir()
    env_file.write_text("JWT_SECRET=legacy\n", encoding="utf-8")
    monkeypatch.setattr(
        gate,
        "list_tracked_env_files",
        lambda root=tmp_path: [env_file.resolve()],
    )
    monkeypatch.setattr(gate, "_ROOT", tmp_path)
    findings = gate.scan_repo(tmp_path)
    baseline = tmp_path / "baseline.json"
    gate.write_baseline(baseline, findings)
    # Same secret still present → OK under baseline.
    assert gate.main(["--baseline", str(baseline)]) == 0


def test_baseline_new_secret_fails(gate: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / "env" / ".env"
    env_file.parent.mkdir()
    env_file.write_text("JWT_SECRET=legacy\n", encoding="utf-8")
    monkeypatch.setattr(
        gate,
        "list_tracked_env_files",
        lambda root=tmp_path: [env_file.resolve()],
    )
    monkeypatch.setattr(gate, "_ROOT", tmp_path)
    findings = gate.scan_repo(tmp_path)
    baseline = tmp_path / "baseline.json"
    gate.write_baseline(baseline, findings)
    env_file.write_text("JWT_SECRET=legacy\nOPENAI_API_KEY=brand-new\n", encoding="utf-8")
    assert gate.main(["--baseline", str(baseline)]) == 1


def test_baseline_prune_shrinks(gate: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / "env" / ".env"
    env_file.parent.mkdir()
    env_file.write_text("JWT_SECRET=legacy\nOPENAI_API_KEY=also\n", encoding="utf-8")
    monkeypatch.setattr(
        gate,
        "list_tracked_env_files",
        lambda root=tmp_path: [env_file.resolve()],
    )
    monkeypatch.setattr(gate, "_ROOT", tmp_path)
    baseline = tmp_path / "baseline.json"
    gate.write_baseline(baseline, gate.scan_repo(tmp_path))
    before = len(json.loads(baseline.read_text(encoding="utf-8"))["findings"])
    env_file.write_text("JWT_SECRET=legacy\n", encoding="utf-8")
    assert gate.main(["--baseline", str(baseline), "--prune"]) == 0
    after = len(json.loads(baseline.read_text(encoding="utf-8"))["findings"])
    assert after == 1
    assert after < before
    blob = baseline.read_text(encoding="utf-8")
    assert "legacy" not in blob
    assert "also" not in blob


def test_baseline_messages_omit_values(gate: ModuleType, tmp_path: Path) -> None:
    from dataclasses import asdict

    path = tmp_path / ".env"
    secret = "super-secret-value-xyz"
    path.write_text(f"JWT_SECRET={secret}\n", encoding="utf-8")
    hits = gate.collect_findings(path, root=tmp_path)
    assert hits
    assert secret not in hits[0].message()
    assert secret not in json.dumps(asdict(hits[0]))
