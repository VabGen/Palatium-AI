"""CI contract: the Postgres jobs exist and cannot degrade silently (082, 075).

The durable extract queue (M3) is SQL — ``FOR UPDATE SKIP LOCKED``, lease renew, the
``dead`` transition, atomic enqueue. All of it was unverified in CI because
``tests/integration`` skipped whenever ``DATABASE_URL`` was absent, and *every* CI job
lacked it: the suite reported green while testing nothing. Rules make the wiring a
contract rather than a habit, so this file pins:

* the integration job exists, brings its own Postgres, and runs the integration suite;
* the memory query p95 job exists, migrates first, and runs the pgvector latency eval;
* every workflow Postgres service uses the *same digest* as ``docker-compose.yml`` (025) —
  an independently drifting pin is exactly the failure 025 forbids;
* ``PALATIUM_REQUIRE_DB=1`` is set, so a lost ``DATABASE_URL`` fails the job instead of
  quietly restoring the skip.
"""

from __future__ import annotations

import importlib.util

from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
PERF_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "perf-nightly.yml"
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"
INTEGRATION_CONFTEST = REPO_ROOT / "tests" / "integration" / "conftest.py"

_JOB = "integration-db"
_LATENCY_JOB = "memory-query-latency"
_LATENCY_TEST = "tests/perf/test_memory_query_latency.py"


def _workflow() -> dict[str, Any]:
    loaded = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict), "ci.yml must parse to a mapping"
    return loaded


def _job() -> dict[str, Any]:
    jobs: dict[str, Any] = _workflow().get("jobs", {})
    assert _JOB in jobs, f"CI job {_JOB!r} is missing: the Postgres SQL paths have no gate"
    job = jobs[_JOB]
    assert isinstance(job, dict), f"job {_JOB!r} must be a mapping"
    return job


def _job_env() -> dict[str, str]:
    env = _job().get("env", {})
    assert isinstance(env, dict), f"job {_JOB!r} must declare env"
    return {str(key): str(value) for key, value in env.items()}


def _run_commands() -> list[str]:
    """Every ``run:`` body of the job, in declaration order."""
    steps = [step for step in _job().get("steps", []) if isinstance(step, dict) and "run" in step]
    return [str(step["run"]) for step in steps]


def _compose_postgres_image() -> str:
    compose = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))
    return str(compose["services"]["postgres"]["image"])


def test_job_runs_the_integration_suite_against_postgres() -> None:
    commands = _run_commands()
    assert any("pytest" in command and "tests/integration" in command for command in commands), (
        f"job {_JOB!r} must run tests/integration, otherwise the queue/graph SQL stays untested"
    )
    services = _job().get("services", {})
    assert "postgres" in services, f"job {_JOB!r} must provide a postgres service"


def test_migrations_run_before_the_tests() -> None:
    """Schema from migrations, never from test code (075): otherwise the suite passes on a schema prod lacks."""
    commands = _run_commands()
    migrations = next((i for i, command in enumerate(commands) if "alembic upgrade head" in command), None)
    tests = next((i for i, command in enumerate(commands) if "tests/integration" in command), None)
    assert migrations is not None, f"job {_JOB!r} must run `alembic upgrade head`"
    assert tests is not None
    assert migrations < tests, "migrations must run before the integration tests"


def test_service_image_shares_the_compose_digest() -> None:
    """025: one image, one pin. A second hand-maintained digest is drift waiting to happen."""
    service = _job()["services"]["postgres"]
    image = str(service["image"])
    assert "@sha256:" in image, f"service image must be digest-pinned (025): {image!r}"
    assert image == _compose_postgres_image(), (
        f"the CI service image must be the exact docker-compose.yml pin; ci={image!r} compose={_compose_postgres_image()!r}"
    )


def test_missing_database_url_fails_instead_of_skipping() -> None:
    """The whole point of E4b: absence of a DB must be red, not a silently skipped suite."""
    assert _job_env().get("PALATIUM_REQUIRE_DB") == "1"


def test_database_url_matches_the_service_credentials() -> None:
    """Alembic reads POSTGRES_*, the tests read DATABASE_URL — disagreeing pairs fail at run time."""
    env = _job_env()
    service_env = _job()["services"]["postgres"]["env"]

    dsn = urlsplit(env["DATABASE_URL"])
    assert dsn.scheme == "postgresql+asyncpg"
    assert dsn.hostname == env["POSTGRES_HOST"], "DATABASE_URL and POSTGRES_HOST must point at the same DB"
    assert dsn.port == int(env["POSTGRES_PORT"]), "DATABASE_URL and POSTGRES_PORT must agree"
    assert dsn.username == env["POSTGRES_USER"] == str(service_env["POSTGRES_USER"])
    assert dsn.password == env["POSTGRES_PASSWORD"] == str(service_env["POSTGRES_PASSWORD"])
    assert dsn.path.lstrip("/") == env["POSTGRES_DB"] == str(service_env["POSTGRES_DB"])

    # The published host port is what the job (running on the runner, not in the service
    # container) actually dials; a mismatch here is a connection-refused at run time.
    published = [str(entry) for entry in _job()["services"]["postgres"]["ports"]]
    assert f"{env['POSTGRES_PORT']}:5432" in published, (
        f"postgres service ports {published} do not publish POSTGRES_PORT={env['POSTGRES_PORT']}"
    )


def _load_integration_conftest() -> Any:
    spec = importlib.util.spec_from_file_location("_integration_conftest_contract", INTEGRATION_CONFTEST)
    assert spec is not None, "integration conftest must be loadable from disk"
    assert spec.loader is not None, "integration conftest must be loadable from disk"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("value", ("1", "true", "YES", " 1 "))
def test_require_database_flag_accepts_explicit_truthy_values(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("PALATIUM_REQUIRE_DB", value)
    assert _load_integration_conftest()._require_database_enabled() is True


@pytest.mark.parametrize("value", ("", "0", "false", "no"))
def test_require_database_flag_defaults_to_skipping(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    """Local runs without a database must keep skipping — only the owning job opts in."""
    monkeypatch.setenv("PALATIUM_REQUIRE_DB", value)
    assert _load_integration_conftest()._require_database_enabled() is False


def _jobs(workflow: Path) -> dict[str, dict[str, Any]]:
    loaded = yaml.safe_load(workflow.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict), f"{workflow.name} must parse to a mapping"
    jobs = loaded.get("jobs", {})
    assert isinstance(jobs, dict), f"{workflow.name} must declare jobs"
    return {str(name): job for name, job in jobs.items() if isinstance(job, dict)}


def _postgres_image(job: dict[str, Any]) -> str | None:
    services = job.get("services", {})
    if not isinstance(services, dict):
        return None
    postgres = services.get("postgres", {})
    if not isinstance(postgres, dict):
        return None
    image = postgres.get("image")
    return None if image is None else str(image)


def test_every_workflow_postgres_service_shares_the_compose_digest() -> None:
    """025: one image, one pin — not one pin per workflow that happens to need a database."""
    expected = _compose_postgres_image()
    offenders = [
        f"{workflow.name}:{job_name}={image!r}"
        for workflow in sorted(WORKFLOWS_DIR.glob("*.yml"))
        for job_name, job in _jobs(workflow).items()
        if (image := _postgres_image(job)) is not None and image != expected
    ]
    assert not offenders, f"workflow Postgres services must use the docker-compose.yml pin {expected!r}: {offenders}"


def test_latency_job_owns_a_database_and_runs_the_p95_eval() -> None:
    """The p95 gate is only a gate if its job actually reaches a pgvector cluster (060, 075)."""
    jobs = _jobs(PERF_WORKFLOW)
    assert _LATENCY_JOB in jobs, f"{PERF_WORKFLOW.name} must run the memory query latency eval"
    job = jobs[_LATENCY_JOB]

    assert _postgres_image(job) is not None, f"job {_LATENCY_JOB!r} must provide a postgres service"
    commands = [str(step["run"]) for step in job.get("steps", []) if isinstance(step, dict) and "run" in step]
    latency = next((index for index, command in enumerate(commands) if _LATENCY_TEST in command), None)
    migrations = next((index for index, command in enumerate(commands) if "alembic upgrade head" in command), None)
    assert latency is not None, f"job {_LATENCY_JOB!r} must run {_LATENCY_TEST}"
    assert migrations is not None, f"job {_LATENCY_JOB!r} must run `alembic upgrade head`"
    assert migrations < latency, "migrations must run before the latency eval"

    env = job.get("env", {})
    assert isinstance(env, dict)
    assert {str(key): str(value) for key, value in env.items()}.get("PALATIUM_REQUIRE_DB") == "1"


# ── the disposable-cluster job ────────────────────────────────────────────────────────────
# Two write-path tests refuse a shared database *by design* (db_target_guard.py: 127.0.0.1,
# 55432, database name ending in `_disposable`), so `integration-db` above skips them — and
# a skip looks exactly like a pass in the summary. This job owns such a cluster, therefore
# it must skip nothing. Every assertion below exists because "0 skipped" can be true while
# testing nothing: an empty selection, a pipe that returns tee's status, a detector that
# stopped matching after a pytest upgrade.

_DISPOSABLE_JOB = "integration-db-disposable"
#: ``file -> its skip tag``. The tag differs on purpose: the RLS-role test refuses a shared
#: database because observing the policy needs a role it must *create* (``[rls-role]``), while
#: the other two refuse it because the write itself is destructive (``[disposable-only]``).
#: Both kinds skip in the ordinary job and neither may skip here.
_DISPOSABLE_TESTS: dict[str, str] = {
    "tests/integration/test_memory_rls_tenant_isolation.py": "[disposable-only]",
    "tests/integration/test_message_feedback_postgres.py": "[rls-role]",
    "tests/integration/test_memory_put_embedding_failed.py": "[disposable-only]",
}
#: Deliberately not the shared "test": a job that dials the compose cluster by mistake must
#: fail on auth, not write there.
_THROWAWAY_PASSWORD = "ci-disposable-throwaway"


def _disposable_job() -> dict[str, Any]:
    jobs: dict[str, Any] = _workflow().get("jobs", {})
    assert _DISPOSABLE_JOB in jobs, (
        f"CI job {_DISPOSABLE_JOB!r} is missing: both write-path tests refuse a shared database, "
        "so without a disposable cluster they only ever skip"
    )
    job = jobs[_DISPOSABLE_JOB]
    assert isinstance(job, dict), f"job {_DISPOSABLE_JOB!r} must be a mapping"
    return job


def _disposable_env() -> dict[str, str]:
    env = _disposable_job().get("env", {})
    assert isinstance(env, dict), f"job {_DISPOSABLE_JOB!r} must declare env"
    return {str(key): str(value) for key, value in env.items()}


def _disposable_commands() -> list[tuple[str, str]]:
    """``(step name, run body)`` for every ``run:`` step of the disposable job."""
    steps = _disposable_job().get("steps", [])
    return [(str(step.get("name", "")), str(step["run"])) for step in steps if isinstance(step, dict) and "run" in step]


def _step_body(fragment: str) -> str:
    body = next((body for name, body in _disposable_commands() if fragment in name), "")
    assert body, f"step matching {fragment!r} is missing from job {_DISPOSABLE_JOB!r}"
    return body


def test_disposable_job_targets_the_guarded_cluster() -> None:
    """The guard is a predicate, not a convention: host, port and name must be its triple."""
    env = _disposable_env()
    service_env = {str(k): str(v) for k, v in _disposable_job()["services"]["postgres"]["env"].items()}

    assert env["POSTGRES_HOST"] == "127.0.0.1", "db_target_guard only accepts the loopback disposable host"
    assert env["POSTGRES_PORT"] == "55432", "db_target_guard only accepts the disposable port"
    assert env["POSTGRES_DB"].endswith("_disposable"), "the database name suffix IS the guard's marker"
    assert env["POSTGRES_DB"] == service_env["POSTGRES_DB"], "the job and the service must name one database"
    published = [str(port) for port in _disposable_job()["services"]["postgres"]["ports"]]
    assert "55432:5432" in published, f"the runner dials the published port, not the container's: {published}"
    assert env["PALATIUM_REQUIRE_DB"] == "1", "a missing DATABASE_URL must fail, not skip"


def test_disposable_job_dsn_agrees_with_the_guard_environment() -> None:
    """``_is_disposable_url`` reads DATABASE_URL, the guard reads POSTGRES_* — one URL, one target."""
    env = _disposable_env()
    dsn = urlsplit(env["DATABASE_URL"])

    assert dsn.scheme == "postgresql+asyncpg", "the app dialect is async, a sync DSN fails at import"
    assert dsn.hostname == env["POSTGRES_HOST"], "127.0.0.1 and 'localhost' are not interchangeable for the guard"
    assert dsn.port == int(env["POSTGRES_PORT"]), "the DSN port must be the published one"
    assert dsn.path.lstrip("/") == env["POSTGRES_DB"], "the DSN database must be the guard's *_disposable name"


def test_disposable_job_uses_a_throwaway_credential_not_the_shared_test_password() -> None:
    """If this job ever dials the compose cluster, auth must fail before a single row is written.

    ``POSTGRES_PASSWORD=test`` is the compose default, so a copy-paste of the ``integration-db``
    job would connect to the working database and pass — the guard protects the URL, this
    protects the wire.
    """
    env = _disposable_env()
    service_env = {str(k): str(v) for k, v in _disposable_job()["services"]["postgres"]["env"].items()}

    assert service_env["POSTGRES_PASSWORD"] == _THROWAWAY_PASSWORD, "the service must not accept the compose password"
    assert env["POSTGRES_PASSWORD"] == _THROWAWAY_PASSWORD, "alembic connects with the job env, not the service env"
    assert urlsplit(env["DATABASE_URL"]).password == _THROWAWAY_PASSWORD, "the DSN is what the tests actually dial"
    assert _THROWAWAY_PASSWORD != "test", "'test' is the compose default; the point is that a wrong host fails on auth"


def test_disposable_job_guards_before_it_migrates() -> None:
    """Proving the target after ``alembic upgrade head`` is proving it after the damage."""
    names = [name for name, _ in _disposable_commands()]
    guard = next((i for i, name in enumerate(names) if "Guard the target" in name), None)
    canary = next((i for i, name in enumerate(names) if "Canary" in name), None)
    migrations = next((i for i, name in enumerate(names) if "Migrations" in name), None)
    tests = next((i for i, name in enumerate(names) if "Memory write paths" in name), None)

    assert guard is not None, "the job must run scripts/db_target_guard.py"
    assert canary is not None, "the job must prove its own detector before trusting it"
    assert migrations is not None, "the job must run `alembic upgrade head`"
    assert tests is not None, "the job must run the two write-path tests"
    assert guard < canary < migrations < tests, f"guard, canary, schema, tests — got {names}"
    assert "scripts/db_target_guard.py" in _step_body("Guard the target")


def test_disposable_job_runs_only_the_write_paths_and_fails_on_any_skip() -> None:
    """A skip here is a lie: the job exists precisely to satisfy the disposable-only guard."""
    body = _step_body("Memory write paths")

    for test_file in _DISPOSABLE_TESTS:
        assert test_file in body, f"{test_file} must be named explicitly — a glob would re-import skips"
    assert "tests/integration " not in body, "the suite glob would run tests that may legitimately skip"
    assert "tests/integration\n" not in body, "the suite glob would run tests that may legitimately skip"
    assert "-rs" in body, "without -rs the SKIPPED summary lines do not exist to grep"
    assert "set -euo pipefail" in body, "without pipefail `| tee` returns tee's status and a failing test reads as green"
    assert "grep -q '^SKIPPED'" in body, "the gate itself"
    assert "exit 1" in body, "detecting a skip must fail the step, printing it is not a gate"
    assert "--junitxml=disposable-junit.xml" in body, "the junit report is the triage artefact when this step fails"


def test_disposable_job_refuses_a_run_that_collected_nothing() -> None:
    """``0 skipped`` is also true for an empty selection, an import error or a renamed summary.

    That is the quietest possible failure: the job reports "no skips" while executing zero
    tests. Requiring a ``<N> passed`` line costs one grep and closes it.
    """
    body = _step_body("Memory write paths")
    passed_check = "grep -qE '[0-9]+ passed'"
    assert passed_check in body, "the step must require proof that something actually passed"
    assert body.index(passed_check) < body.index("grep -q '^SKIPPED'"), (
        "prove the run happened before interpreting the absence of skips"
    )


def test_the_canary_proves_the_detector_runs_on_this_pytest() -> None:
    """The detector is the assertion, so the detector is tested — on the same pytest as the run.

    A pytest upgrade that reworded the short summary would turn the gate into a no-op that
    still exits 0. The canary is a test that skips on purpose: both signals the gate reads
    must appear, or the job fails before the real suite runs.
    """
    body = _step_body("Canary")

    assert "pytest.skip(" in body, "the canary must genuinely skip, not simulate a log line"
    assert "mktemp -d" in body, "the canary must live outside the repo so it cannot be collected by the real run"
    assert "grep -qE '^[0-9]+ skipped'" in body, "signal 1: the summary count"
    assert "grep -q '^SKIPPED.*\\[ci-canary\\]'" in body, "signal 2: the short-summary line the gate greps for"
    assert body.count("exit 1") >= 2, "each blind detector must fail the job, not warn"


def test_disposable_job_shares_the_compose_digest() -> None:
    """The global digest test covers this; failing here names the offending job in one line."""
    image = str(_disposable_job()["services"]["postgres"]["image"])
    assert image == _compose_postgres_image()


def test_the_pinned_test_files_really_are_disposable_only() -> None:
    """The job's premise is that these files skip *because* of the guard — not by accident.

    If one of them stopped skipping on a shared database, the disposable job would be paying
    for a cluster it does not need; if one skipped for another reason, the job would run green
    with a skip that the grep happens to catch only by luck.
    """
    for test_file, tag in _DISPOSABLE_TESTS.items():
        source = (REPO_ROOT / test_file).read_text(encoding="utf-8")
        assert tag in source, f"{test_file} must declare its skip reason {tag!r}"
        assert "_is_disposable_url" in source or "DISPOSABLE_PORT" in source, (
            f"{test_file} must refuse a non-disposable target by the guard's triple"
        )


def test_the_disposable_job_runs_the_message_feedback_rls_test_too() -> None:
    """Its ``[rls-role]`` skip means RLS was never observed in the ordinary job either.

    The file creates ``palatium_app`` and then asserts, through ``pg_roles``, that the role
    bypasses nothing — a skip there is the whole point of the test never happening.
    """
    body = _step_body("Memory write paths")
    file_name = "tests/integration/test_message_feedback_postgres.py"
    assert file_name in body, f"{file_name} must run here: it skips in the ordinary job by design"
    assert file_name in _DISPOSABLE_TESTS
