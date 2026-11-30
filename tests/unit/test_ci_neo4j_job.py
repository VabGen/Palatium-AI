"""CI contract: the graph job exists and cannot pass while testing nothing (075, 025).

``test_neo4j_retention.py`` is the only proof that erasure actually rewrites a node
(``f.text = '[redacted]'``), that the grace window is measured in the graph, and that
``DETACH DELETE`` removes the ``SUPERSEDES`` edges. Its fake-transport siblings prove the
*shape* of the Cypher. Both files are ``[neo4j-optin]``, so before this job every run of
them in CI was a skip — indistinguishable from a pass in the summary.

The assertions mirror ``test_ci_integration_db_job.py`` on purpose: the failure modes are
the same. A job can be green because the service image drifted, because the credentials do
not agree with the fixture, because a glob re-imported skips, because ``| tee`` returned
tee's status, or because the schema step "succeeded" while applying nothing.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
WORKFLOW = WORKFLOWS_DIR / "ci.yml"
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"

_JOB = "integration-neo4j"
_TESTS = (
    "tests/integration/test_neo4j_retention.py",
    "tests/integration/test_neo4j_graph_query.py",
)
#: Deliberately not the compose default: dialing the developer's graph must fail on auth.
_THROWAWAY_PASSWORD = "ci-neo4j-throwaway"
_COMPOSE_DEFAULT_PASSWORD = "palatium-neo4j"
_REQUIRED_CONSTRAINT = "memory_fact_node_id"


def _workflow() -> dict[str, Any]:
    loaded = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict), "ci.yml must parse to a mapping"
    return loaded


def _job() -> dict[str, Any]:
    jobs: dict[str, Any] = _workflow().get("jobs", {})
    assert _JOB in jobs, f"CI job {_JOB!r} is missing: both graph tests only ever skip without it"
    job = jobs[_JOB]
    assert isinstance(job, dict), f"job {_JOB!r} must be a mapping"
    return job


def _service() -> dict[str, Any]:
    services = _job().get("services", {})
    assert isinstance(services, dict), f"job {_JOB!r} must declare services"
    assert "neo4j" in services, f"job {_JOB!r} must provide a neo4j service"
    service = services["neo4j"]
    assert isinstance(service, dict)
    return service


def _env() -> dict[str, str]:
    env = _job().get("env", {})
    assert isinstance(env, dict), f"job {_JOB!r} must declare env"
    return {str(key): str(value) for key, value in env.items()}


def _service_env() -> dict[str, str]:
    env = _service().get("env", {})
    assert isinstance(env, dict), "the neo4j service must declare NEO4J_AUTH"
    return {str(key): str(value) for key, value in env.items()}


def _steps() -> list[tuple[str, str]]:
    steps = _job().get("steps", [])
    return [(str(step.get("name", "")), str(step["run"])) for step in steps if isinstance(step, dict) and "run" in step]


def _step_body(fragment: str) -> str:
    body = next((body for name, body in _steps() if fragment in name), "")
    assert body, f"step matching {fragment!r} is missing from job {_JOB!r}"
    return body


def _compose_neo4j_image() -> str:
    compose = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))
    return str(compose["services"]["neo4j"]["image"])


def test_job_runs_the_graph_suite_against_a_neo4j_service() -> None:
    commands = [body for _, body in _steps()]
    assert any("pytest" in command and _TESTS[0] in command for command in commands), (
        f"job {_JOB!r} must run {_TESTS[0]}, otherwise graph erasure stays unverified"
    )


def test_service_image_shares_the_compose_digest() -> None:
    """025: one image, one pin. A second hand-maintained digest is drift waiting to happen."""
    image = str(_service()["image"])
    assert "@sha256:" in image, f"service image must be digest-pinned (025): {image!r}"
    assert image == _compose_neo4j_image(), (
        f"the CI service image must be the exact docker-compose.yml pin; ci={image!r} compose={_compose_neo4j_image()!r}"
    )


def test_every_workflow_neo4j_service_shares_the_compose_digest() -> None:
    """The global form of the rule above: a second workflow must not invent its own pin."""
    expected = _compose_neo4j_image()
    offenders: list[str] = []
    for workflow in sorted(WORKFLOWS_DIR.glob("*.yml")):
        loaded = yaml.safe_load(workflow.read_text(encoding="utf-8"))
        assert isinstance(loaded, dict), f"{workflow.name} must parse to a mapping"
        for job_name, job in (loaded.get("jobs", {}) or {}).items():
            if not isinstance(job, dict):
                continue
            services = job.get("services", {})
            if not isinstance(services, dict):
                continue
            neo4j = services.get("neo4j", {})
            if isinstance(neo4j, dict) and (image := neo4j.get("image")) is not None and str(image) != expected:
                offenders.append(f"{workflow.name}:{job_name}={str(image)!r}")
    assert not offenders, f"workflow neo4j services must use the docker-compose.yml pin {expected!r}: {offenders}"


def test_the_credential_is_throwaway_and_not_the_compose_default() -> None:
    """If the job ever dials the compose graph, auth must fail before a test node is written."""
    assert _service_env()["NEO4J_AUTH"] == f"neo4j/{_THROWAWAY_PASSWORD}", "the service must not accept the compose password"
    assert _env()["GRAPHITI_NEO4J_PASSWORD"] == _THROWAWAY_PASSWORD, "the fixture reads the job env, not the service env"
    assert _THROWAWAY_PASSWORD != _COMPOSE_DEFAULT_PASSWORD, "'palatium-neo4j' is the compose default; that is the point"


def test_the_job_environment_points_at_the_published_bolt_port() -> None:
    """The runner dials the host port, not the container's: a mismatch is connection-refused."""
    published = [str(port) for port in _service()["ports"]]
    assert "7687:7687" in published, f"the bolt port must be published for the runner: {published}"

    uri = urlsplit(_env()["GRAPHITI_NEO4J_URI"])
    assert uri.scheme == "bolt", "the driver needs a bolt URI, not the HTTP browser endpoint"
    assert uri.hostname == "127.0.0.1", "the runner reaches the service over loopback"
    assert uri.port == 7687, "the URI port must be the published bolt port"
    assert _env()["GRAPHITI_NEO4J_USER"] == "neo4j"


def test_schema_runs_before_the_tests_and_verifies_the_outcome() -> None:
    """``ensure_memory_schema`` logs-and-continues by design, so the call is not the gate.

    Without reading ``SHOW CONSTRAINTS`` back, the step would exit 0 while applying nothing —
    and the retention test would then pass on a graph that lost the uniqueness guarantee.
    """
    names = [name for name, _ in _steps()]
    schema = next((index for index, name in enumerate(names) if "Graph schema" in name), None)
    tests = next((index for index, name in enumerate(names) if "Graph suite" in name), None)
    assert schema is not None, f"job {_JOB!r} must bootstrap the graph schema"
    assert tests is not None
    assert schema < tests, "constraints must exist before the tests write nodes"

    body = _step_body("Graph schema")
    assert "ensure_memory_schema" in body, "the schema has one owner; the step must call it, not re-state the DDL"
    assert "SHOW CONSTRAINTS" in body, "the step must read the outcome back: the helper swallows failures by design"
    assert _REQUIRED_CONSTRAINT in body, "the verified constraint is the uniqueness guarantee (twin active facts)"
    assert "set -euo pipefail" in body


def test_the_run_names_the_files_and_fails_on_any_skip() -> None:
    body = _step_body("Graph suite")

    for test_file in _TESTS:
        assert test_file in body, f"{test_file} must be named explicitly — a glob would re-import skips"
    assert "tests/integration " not in body, "the suite glob would run tests that may legitimately skip"
    assert "-rs" in body, "without -rs the SKIPPED summary lines do not exist to grep"
    assert "set -euo pipefail" in body, "without pipefail `| tee` returns tee's status and a failing test reads as green"
    assert "grep -q '^SKIPPED'" in body, "the gate itself"
    assert "exit 1" in body, "detecting a skip must fail the step, printing it is not a gate"
    assert "--junitxml=neo4j-junit.xml" in body, "the junit report is the triage artefact when this step fails"


def test_the_run_must_prove_that_something_passed() -> None:
    """``0 skipped`` is also true for an empty selection, an import error, a renamed summary."""
    body = _step_body("Graph suite")
    passed_check = "grep -qE '[0-9]+ passed'"
    assert passed_check in body, "the step must require proof that something actually passed"
    assert body.index(passed_check) < body.index("grep -q '^SKIPPED'"), (
        "prove the run happened before interpreting the absence of skips"
    )


def test_the_pinned_files_really_are_opt_in() -> None:
    """The job's premise: these files skip *because* credentials are absent, nothing else.

    If one of them stopped using the shared fixture, the job would pay for a Neo4j it does
    not need; if one skipped for another reason, the grep would catch it by luck, not design.
    """
    for test_file in _TESTS:
        source = (REPO_ROOT / test_file).read_text(encoding="utf-8")
        assert "requires_neo4j" in source, f"{test_file} must gate on the shared fixture"
        conftest = (REPO_ROOT / "tests" / "integration" / "conftest.py").read_text(encoding="utf-8")
        assert "[neo4j-optin]" in conftest, "the shared fixture must carry the closed skip tag"
