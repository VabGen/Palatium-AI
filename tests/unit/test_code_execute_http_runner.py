# tests/unit/test_code_execute_http_runner.py

"""HTTP remote runner client + ASGI app (CODE_EXECUTE_RUNNER_URL)."""

from __future__ import annotations

import json

from pathlib import Path

import httpx
import pytest

from palatium_ai.domain.code_execute.hashing import code_sha256
from palatium_ai.domain.code_execute.types import CodeExecuteJob, CodeExecuteLimits, CodeExecuteResult
from palatium_ai.infrastructure.code_execute.fake_runner import FakeCodeSandboxRunner
from palatium_ai.infrastructure.code_execute.http_runner import HttpCodeSandboxRunner
from palatium_ai.infrastructure.code_execute.http_runner_app import create_app


@pytest.mark.asyncio()
async def test_http_runner_posts_job_and_maps_result(tmp_path: Path) -> None:
    source = 'print("remote")'
    digest = code_sha256(source)
    staged = tmp_path / "in.txt"
    staged.write_text("payload", encoding="utf-8")

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/code-execute/run"
        body = json.loads(request.content.decode("utf-8"))
        assert body["code_sha256"] == digest
        assert body["input_files"][0]["name"] == "in.txt"
        result = CodeExecuteResult(
            job_id=body["job_id"],
            outcome="ok",
            exit_code=0,
            duration_ms=12,
            stdout="remote\n",
            image_digest=body["image_digest"],
        )
        return httpx.Response(200, json=result.model_dump(mode="json"))

    transport = httpx.MockTransport(handler)
    runner = HttpCodeSandboxRunner(base_url="http://runner.test", transport=transport)
    job = CodeExecuteJob(
        job_id="job-http-1",
        code_sha256=digest,
        source_text=source,
        image_digest="palatium-code-execute-dev",
        limits=CodeExecuteLimits(),
        input_files=(("in.txt", str(staged)),),
    )
    out = await runner.run(job)
    assert out.outcome == "ok"
    assert out.stdout == "remote\n"


@pytest.mark.asyncio()
async def test_http_runner_app_with_fake_docker() -> None:
    fake = FakeCodeSandboxRunner()
    app = create_app(runner=fake)
    transport = httpx.ASGITransport(app=app)
    source = 'print("via-app")'
    digest = code_sha256(source)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/v1/code-execute/run",
            json={
                "job_id": "job-app-1",
                "code_sha256": digest,
                "source_text": source,
                "image_digest": "palatium-code-execute-dev",
                "limits": CodeExecuteLimits().model_dump(mode="json"),
                "input_files": [],
            },
        )
    assert response.status_code == 200
    body = response.json()
    assert body["outcome"] == "ok"
    assert "via-app" in body["stdout"]


@pytest.mark.asyncio()
async def test_http_runner_app_rejects_hash_mismatch() -> None:
    app = create_app(runner=FakeCodeSandboxRunner())
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/v1/code-execute/run",
            json={
                "job_id": "job-bad",
                "code_sha256": "0" * 64,
                "source_text": "print(1)",
                "image_digest": "palatium-code-execute-dev",
                "limits": CodeExecuteLimits().model_dump(mode="json"),
                "input_files": [],
            },
        )
    assert response.status_code == 400
