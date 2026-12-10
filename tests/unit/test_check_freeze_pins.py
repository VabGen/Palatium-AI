"""The freeze-pin checker must resolve both pin shapes and never skip silently.

``docs/agent_s_grader.sha256`` pins a *computed* canonical JSON payload
(``agent_s_eval.grader_sha256()``), not a file: a path-only checker reported it as
``missing`` while the pin was intact. The reverse mistake — skipping an unknown label —
would turn a typo into a green report, so the tests cover both directions.
"""

from __future__ import annotations

import sys

from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPTS = _REPO_ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from check_freeze_pins import check_pin, iter_results, main, read_pins  # noqa: E402


def test_every_repository_pin_resolves() -> None:
    """0 mismatches, 0 missing — and the report is not vacuous."""
    pins = read_pins()
    assert len(pins) >= 12, f"only {len(pins)} pins found"
    assert any(pin.target == "agent_s_grader" for pin in pins), "the canonical-JSON pin is not read"
    results = list(iter_results())
    assert [result.pin for result in results] == list(pins)
    assert all(result.state == "ok" for result in results), [
        (result.pin.freeze, result.pin.target, result.state) for result in results if result.state != "ok"
    ]


def test_main_exits_zero_and_prints_zero_zero(capsys: object) -> None:
    assert main([]) == 0
    out = capsys.readouterr().out  # type: ignore[attr-defined]
    assert "mismatches=0 missing=0" in out


def test_canonical_json_pin_is_mismatch_when_the_payload_moves(tmp_path: Path) -> None:
    """The label resolves through the computed payload, so a wrong hash is a mismatch."""
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "agent_s_grader.sha256").write_text("0" * 64 + "  agent_s_grader\n", encoding="utf-8")
    pin = read_pins(docs)[0]
    from palatium_ai.domain.mcp.agent_s_eval import grader_sha256

    result = check_pin(pin, {"agent_s_grader": grader_sha256})
    assert result.state == "mismatch"
    assert result.actual == grader_sha256()


def test_unknown_label_is_missing_not_skipped(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "mystery.sha256").write_text("0" * 64 + "  agent_unknown_grader\n", encoding="utf-8")
    pin = read_pins(docs)[0]
    result = check_pin(pin, {})
    assert result.state == "missing"
    assert main(["--docs-dir", str(docs)]) == 1


def test_file_pin_is_canonical_across_line_endings(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    target = tmp_path / "artifact.py"
    from palatium_ai.application.agents.evals.canonical_hash import sha256_canonical_bytes

    digest = sha256_canonical_bytes(b"one\ntwo\n")
    target.write_bytes(b"one\r\ntwo\r\n")
    (docs / "fixture.sha256").write_text(f"{digest}  {target.as_posix()}\n", encoding="utf-8")
    result = check_pin(read_pins(docs)[0], {})
    assert result.state == "ok"
