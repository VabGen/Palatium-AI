"""CI contract: the global coverage floor is pinned *and* enforced (075, 084, I12).

docs/slo.md (2026-11-23) records the ratchet: the same command CI runs
(``scripts/ci_quality.py`` → ``pytest tests --ignore=tests/invariants``) measured
83.84% by the gate's own aggregation (pytest-cov's branch-inclusive total on the same
run was 81.13%), and the floor was pinned at 83.5% (measured - 0.3pp). The number
alone is not a gate: ``ci_quality.py`` enforces ``PALATIUM_COV_MIN_GLOBAL`` *only*
when it is set, so a workflow edit that drops the env var would silently turn the
ratchet back into a report. Both halves are pinned here — the workflow sets the
floor, and ``_enforce_coverage`` really raises below it.
"""

from __future__ import annotations

import importlib.util
import sys

from pathlib import Path
from typing import Any, Protocol, cast

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
_WORKFLOW = _REPO_ROOT / ".github" / "workflows" / "ci.yml"
_SCRIPT_PATH = _REPO_ROOT / "scripts" / "ci_quality.py"
_QUALITY_JOB = "quality"


class _QualityGateModule(Protocol):
    """Only the surface of ``scripts/ci_quality.py`` these tests touch."""

    _POLICIES_COVERAGE_TARGET: float
    _GLOBAL_COVERAGE_TARGET: str

    def _coverage_summary(self) -> tuple[float, float]:
        """Measured ``(global_percent, policies_percent)``; patched per test."""
        ...

    def _enforce_coverage(self) -> None:
        """Gate under test."""
        ...


def _load_module() -> _QualityGateModule:
    """Import ``scripts/ci_quality.py`` without making ``scripts`` a package."""
    spec = importlib.util.spec_from_file_location("ci_quality_coverage_under_test", _SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["ci_quality_coverage_under_test"] = module
    spec.loader.exec_module(module)
    return cast("_QualityGateModule", module)


def _quality_job() -> dict[str, Any]:
    loaded: object = yaml.safe_load(_WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict), "ci.yml must parse to a mapping"
    jobs = loaded.get("jobs", {})
    assert isinstance(jobs, dict), "ci.yml must declare jobs"
    job = jobs.get(_QUALITY_JOB)
    assert isinstance(job, dict), f"CI job {_QUALITY_JOB!r} is missing"
    return job


def _pinned_floor() -> float:
    env = _quality_job().get("env", {})
    assert isinstance(env, dict), "the quality job must carry an env mapping"
    raw = env.get("PALATIUM_COV_MIN_GLOBAL")
    assert raw is not None, "coverage ratchet was un-pinned: PALATIUM_COV_MIN_GLOBAL is missing"
    return float(raw)


def test_the_quality_job_pins_a_global_coverage_floor() -> None:
    """A floor must be a real percentage, not an empty string or a placeholder."""
    floor = _pinned_floor()

    assert 0.0 < floor < 100.0


def test_the_pinned_floor_stays_a_ratchet() -> None:
    """The value may rise with a new measurement; it may not silently collapse to a token floor."""
    assert _pinned_floor() >= 83.0


def test_the_policy_subtree_floor_is_not_relaxed() -> None:
    """``domain/policies`` keeps its documented 90% target (docs/max-pro-level-tz.md §13/§15)."""
    assert _load_module()._POLICIES_COVERAGE_TARGET >= 90.0


def test_measured_coverage_below_the_floor_fails_the_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The env var is the gate: below it the quality job must exit non-zero, not print."""
    module = _load_module()
    floor = _pinned_floor()
    monkeypatch.setattr(module, "_GLOBAL_COVERAGE_TARGET", str(floor))
    monkeypatch.setattr(module, "_coverage_summary", lambda: (floor - 0.01, 95.0))

    with pytest.raises(SystemExit) as excinfo:
        module._enforce_coverage()

    assert "PALATIUM_COV_MIN_GLOBAL" in str(excinfo.value)


def test_measured_coverage_at_the_floor_passes_the_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exactly at the floor is a pass: the ratchet is ``<``, not ``<=``."""
    module = _load_module()
    floor = _pinned_floor()
    monkeypatch.setattr(module, "_GLOBAL_COVERAGE_TARGET", str(floor))
    monkeypatch.setattr(module, "_coverage_summary", lambda: (floor, 95.0))

    module._enforce_coverage()


def test_an_unset_floor_reports_instead_of_failing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Local runs without CI's env keep working — the script says the floor is not enforced."""
    module = _load_module()
    monkeypatch.setattr(module, "_GLOBAL_COVERAGE_TARGET", "")
    monkeypatch.setattr(module, "_coverage_summary", lambda: (1.0, 95.0))

    module._enforce_coverage()
