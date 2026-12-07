# tests/unit/test_code_execute_isolation.py

"""Isolation contract + Fake runner red-team checks (ADR 0029)."""

from __future__ import annotations

import pytest

from palatium_ai.domain.code_execute.hashing import code_sha256
from palatium_ai.domain.code_execute.isolation import docker_create_kwargs
from palatium_ai.domain.code_execute.types import CodeExecuteJob, CodeExecuteLimits, CodeExecuteResult
from palatium_ai.infrastructure.code_execute.fake_runner import FakeCodeSandboxRunner


def test_docker_create_kwargs_forbid_docker_sock() -> None:
    with pytest.raises(ValueError, match=r"docker\.sock"):
        docker_create_kwargs(
            image="palatium-code-execute-dev",
            limits=CodeExecuteLimits(),
            binds=("/var/run/docker.sock:/var/run/docker.sock",),
        )


def test_docker_create_kwargs_network_none_and_hardening() -> None:
    spec = docker_create_kwargs(image="palatium-code-execute-dev", limits=CodeExecuteLimits())
    assert spec["network_mode"] == "none"
    assert spec["read_only"] is True
    assert spec["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in spec["security_opt"]
    host = spec["host_config"]
    assert isinstance(host, dict)
    assert host["NetworkMode"] == "none"
    assert host["ReadonlyRootfs"] is True
    env = spec["environment"]
    assert isinstance(env, dict)
    assert "DATABASE_URL" not in env
    assert "POSTGRES_PASSWORD" not in env


@pytest.mark.asyncio()
async def test_fake_runner_applies_isolation_before_script() -> None:
    runner = FakeCodeSandboxRunner()
    source = 'print("ok")'
    job = CodeExecuteJob(
        job_id="job-1",
        code_sha256=code_sha256(source),
        source_text=source,
        image_digest="palatium-code-execute-dev",
    )
    result = await runner.run(job)
    assert result.outcome == "ok"
    assert runner.last_create_kwargs is not None
    assert runner.last_create_kwargs["network_mode"] == "none"


@pytest.mark.asyncio()
async def test_fake_runner_scripts_timeout_outcome() -> None:
    runner = FakeCodeSandboxRunner()
    source = "raise SystemExit(1)"
    digest = code_sha256(source)
    runner.scripted[digest] = CodeExecuteResult(
        job_id="x",
        outcome="timeout",
        duration_ms=10_000,
    )
    job = CodeExecuteJob(
        job_id="job-t",
        code_sha256=digest,
        source_text=source,
        image_digest="palatium-code-execute-dev",
    )
    result = await runner.run(job)
    assert result.outcome == "timeout"
