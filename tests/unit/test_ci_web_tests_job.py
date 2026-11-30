"""CI contract: the pending-orb unit test runs in its own Node job (084, I12).

`web/tests/unit/pending-orb.test.ts` guards the thinking-orbs integration in the widget.
Nothing about it depends on the Python suite, and locally it may simply not run ("no Node
runtime"), so the temptation is to leave it unreported or to mock it away. This file makes
the CI wiring a contract instead: the job exists, it uses the same pinned Node and
lockfile as the full frontend gate, and it names this file.

The repository-level rule the user asked for is honesty in the report — "not run locally:
no Node runtime" — not a skip somewhere in the Python suite.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
ORB_TEST = Path("web") / "tests" / "unit" / "pending-orb.test.ts"

_JOB = "web-tests"


def _jobs() -> dict[str, dict[str, Any]]:
    loaded: object = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict), "ci.yml must parse to a mapping"
    jobs = loaded.get("jobs", {})
    assert isinstance(jobs, dict), "ci.yml must declare jobs"
    return {str(name): job for name, job in jobs.items() if isinstance(job, dict)}


def _job() -> dict[str, Any]:
    jobs = _jobs()
    assert _JOB in jobs, f"CI job {_JOB!r} is missing: the orb test would only run behind the slow frontend gate"
    return jobs[_JOB]


def _commands(job: dict[str, Any]) -> list[str]:
    steps = job.get("steps", [])
    assert isinstance(steps, list)
    return [str(step["run"]) for step in steps if isinstance(step, dict) and "run" in step]


def _uses(job: dict[str, Any]) -> list[str]:
    steps = job.get("steps", [])
    assert isinstance(steps, list)
    return [str(step["uses"]) for step in steps if isinstance(step, dict) and "uses" in step]


def test_the_orb_test_file_exists_where_the_job_points() -> None:
    assert (REPO_ROOT / ORB_TEST).is_file(), f"{ORB_TEST} is the subject of job {_JOB!r}"


def test_the_job_runs_that_file_with_vitest() -> None:
    commands = _commands(_job())
    target = ORB_TEST.as_posix().removeprefix("web/")

    assert any("vitest run" in command and target in command for command in commands), (
        f"job {_JOB!r} must run `vitest run {target}`, got {commands}"
    )


def test_the_job_uses_node_and_the_same_lockfile_as_the_frontend_gate() -> None:
    """A second Node version is a second environment; the two gates must not drift (025)."""
    job = _job()
    assert any("actions/setup-node" in use for use in _uses(job)), f"job {_JOB!r} needs setup-node"

    setup = next(step for step in job["steps"] if isinstance(step, dict) and "setup-node" in str(step.get("uses")))
    with_block = setup.get("with", {})
    assert isinstance(with_block, dict)
    assert str(with_block.get("node-version")) == "22"
    assert str(with_block.get("cache-dependency-path")) == "web/package-lock.json"

    frontend = _jobs().get("frontend")
    assert frontend is not None, "the full frontend gate must keep running the whole suite"


def test_the_job_installs_from_the_lockfile() -> None:
    assert any(command.strip() == "npm ci" for command in _commands(_job())), f"job {_JOB!r} must run `npm ci`"
