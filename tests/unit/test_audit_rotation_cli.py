"""The rotation CLI and the verifier agree on the hot/cold boundary (040).

The unit tests pin the rotation math; this one pins the **wiring**: default dry-run writes
nothing, ``--apply`` produces a hot file that ``verify_audit_chain.py --anchor-file`` accepts,
and the two scripts agree on where the boundary is. A library that is right but wired wrong is
the failure mode that matters here — the daily job would go red on a healthy chain.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_ROTATE = _REPO_ROOT / "scripts" / "rotate_audit_chain.py"
_VERIFY = _REPO_ROOT / "scripts" / "verify_audit_chain.py"


def _run(script: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run a repo script with the test interpreter (same venv, same package resolution)."""
    env = {k: v for k, v in os.environ.items() if k != "AUDIT_LOG_FILE"}
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(  # noqa: S603 — fixed argv: this interpreter + in-repo script
        [sys.executable, str(script), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )


def _write_chain(path: Path, ages: list[int]) -> None:
    from datetime import UTC, datetime, timedelta

    from palatium_ai.core.observability.audit import AuditChainLogger

    base = datetime(2026, 11, 19, 0, 0, 0, tzinfo=UTC)
    logger = AuditChainLogger(file_path=path)
    for index, age in enumerate(ages):
        logger.append(
            timestamp=(base - timedelta(days=age)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            conversation_id="conv-1",
            event=f"event_{index}",
        )


def test_dry_run_is_the_default_and_writes_nothing(tmp_path: Path) -> None:
    hot = tmp_path / "audit-chain.log"
    _write_chain(hot, ages=[400, 300, 1])
    before = hot.read_bytes()

    result = _run(_ROTATE, "--hot", str(hot), "--cold-dir", str(tmp_path / "archive"), "--keep-days", "90")

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["applied"] is False
    assert payload["rotate_records"] == 2
    assert hot.read_bytes() == before
    assert not (tmp_path / "archive").exists()


def test_apply_then_verify_with_the_anchor_file(tmp_path: Path) -> None:
    hot = tmp_path / "audit-chain.log"
    cold_dir = tmp_path / "archive"
    _write_chain(hot, ages=[400, 300, 1])

    applied = _run(_ROTATE, "--hot", str(hot), "--cold-dir", str(cold_dir), "--keep-days", "90", "--apply")
    assert applied.returncode == 0, applied.stderr
    report = json.loads(applied.stdout)
    assert report["applied"] is True
    assert report["cold_errors"] == []
    assert report["hot_errors"] == []

    cold = Path(report["cold"])
    assert cold.parent == cold_dir
    assert cold.exists()

    # Cold verifies from genesis; hot verifies only with the cold tail as its anchor.
    assert _run(_VERIFY, "--file", str(cold)).returncode == 0
    assert _run(_VERIFY, "--file", str(hot), "--anchor-file", str(cold)).returncode == 0
    without_anchor = _run(_VERIFY, "--file", str(hot))
    assert without_anchor.returncode == 1
    assert "chain break" in without_anchor.stderr


def test_the_cli_reports_cold_inventory(tmp_path: Path) -> None:
    cold_dir = tmp_path / "archive"
    cold_dir.mkdir()
    (cold_dir / "audit-chain.20261101T000000Z.cold.log").write_text("{}\n", encoding="utf-8")

    result = _run(_ROTATE, "--list-cold", "--cold-dir", str(cold_dir))

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["files"][0]["past_retention"] is False
    assert payload["files"][0]["rotated_at"] == "2026-11-01T00:00:00Z"
