# tests/unit/test_baseline_run_log_is_redacted.py

"""``pytest.log`` must never carry a credential (050, DoD of the live-baseline runner).

``baseline._run_node`` writes the child pytest's stdout+stderr verbatim, so whatever a
traceback decides to print becomes an artifact on disk. A real run leaked a gateway key
through a frame echo, which is why the write point now masks and reports.

Three contracts, each pinned separately:

* masking covers the credential shapes this project actually issues (``sk-``, AWS key id,
  GitHub token, bearer header) — a single pattern would leave the next provider open;
* the signal is truthful: a log *with* a secret returns ``True`` and one without returns
  ``False``, so the caller's fail-closed branch is not decorative;
* the bytes on disk are masked even when the raw text had several credentials.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from palatium_ai.application.agents.evals.hardening.baseline import _write_run_log

#: Real-shaped values, one per rule. Kept as constants so the assertion message names the
#: rule instead of pasting a credential into a failure report.
SECRETS: tuple[tuple[str, str], ...] = (
    ("openai_key", "sk-3b472smAsxsCSltfv1xgAA"),
    ("aws_access_key", "AKIAIOSFODNN7EXAMPL2"),
    ("github_token", "ghp_16C7e42F292c6912E7710c838347Ae178B4a"),
    ("bearer_token", "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"),
)


@pytest.mark.parametrize("rule,secret", SECRETS)
def test_a_run_log_carrying_a_secret_is_masked_and_flagged(tmp_path: Path, rule: str, secret: str) -> None:
    """Every credential shape is masked, and the caller is told the artifact is tainted."""
    log_path = tmp_path / "pytest.log"
    raw = f"│            api_key = '{secret}'                         │\nE   RuntimeError: provider 500\n"

    leaked = _write_run_log(log_path, raw, "")

    written = log_path.read_text(encoding="utf-8")
    assert leaked is True, f"{rule}: the caller must fail closed"
    assert secret not in written, f"{rule}: the credential reached the artifact"
    assert "[REDACTED]" in written, f"{rule}: the value must be replaced, not dropped silently"
    assert "RuntimeError: provider 500" in written, f"{rule}: the failure itself must survive"


def test_a_clean_run_log_is_written_verbatim_and_not_flagged(tmp_path: Path) -> None:
    """No false positive: a normal failure output is stored as-is, byte for byte."""
    log_path = tmp_path / "pytest.log"
    raw = "E   AssertionError: assert 1 == 2\n1 failed in 0.31s\n"

    leaked = _write_run_log(log_path, raw, "warning: plugin reloaded\n")

    assert leaked is False
    assert log_path.read_text(encoding="utf-8") == f"{raw}\nwarning: plugin reloaded\n"


def test_several_credentials_in_one_log_are_all_masked(tmp_path: Path) -> None:
    """One renderer can echo a whole env block; masking must not stop at the first hit."""
    log_path = tmp_path / "pytest.log"
    env_dump = "\n".join(f"{rule}: {secret}" for rule, secret in SECRETS)

    leaked = _write_run_log(log_path, env_dump, "")

    written = log_path.read_text(encoding="utf-8")
    assert leaked is True
    for rule, secret in SECRETS:
        assert secret not in written, f"{rule}: survived the redaction"


def test_the_masked_log_still_locates_the_failure(tmp_path: Path) -> None:
    """The reason ``--tb=line`` is enough: nodeid + message are what the operator reads."""
    log_path = tmp_path / "pytest.log"
    raw = (
        "FAILED tests/evals/test_live_formatter.py::test_emit - RuntimeError: provider 500\n"
        "E   RuntimeError: provider 500\n"
        "tests/evals/test_live_formatter.py:42: RuntimeError: provider 500\n"
    )

    _write_run_log(log_path, raw, "")

    written = log_path.read_text(encoding="utf-8")
    assert "tests/evals/test_live_formatter.py::test_emit" in written
    assert "provider 500" in written
    assert "test_live_formatter.py:42" in written
