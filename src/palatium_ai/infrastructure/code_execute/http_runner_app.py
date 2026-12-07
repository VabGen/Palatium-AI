# src/palatium_ai/infrastructure/code_execute/http_runner_app.py

"""Minimal ASGI app for a remote code-execute runner (CODE_EXECUTE_RUNNER_URL).

Owns Docker on the disposable host; the API posts jobs here and never mounts
docker.sock when ``CODE_EXECUTE_RUNNER_URL`` is set. Run with::

    uvicorn palatium_ai.infrastructure.code_execute.http_runner_app:app --host 0.0.0.0 --port 8091
"""

from __future__ import annotations

import base64
import tempfile

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from palatium_ai.domain.code_execute.hashing import code_sha256
from palatium_ai.domain.code_execute.ports import CodeSandboxRunnerPort
from palatium_ai.domain.code_execute.types import CodeExecuteJob, CodeExecuteLimits, CodeExecuteResult
from palatium_ai.infrastructure.code_execute.docker_runner import DockerCodeSandboxRunner


class _WireInputFile(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1, max_length=255)
    content_b64: str = Field(min_length=1, max_length=16_000_000)


class _WireJob(BaseModel):
    model_config = ConfigDict(frozen=True)

    job_id: str = Field(min_length=1, max_length=64)
    code_sha256: str = Field(min_length=64, max_length=64)
    source_text: str = Field(min_length=1, max_length=200_000)
    image_digest: str = Field(min_length=1, max_length=256)
    limits: CodeExecuteLimits = Field(default_factory=CodeExecuteLimits)
    input_files: tuple[_WireInputFile, ...] = ()


def create_app(*, runner: CodeSandboxRunnerPort | None = None) -> FastAPI:
    """Build the runner ASGI app (injectable runner for unit tests)."""
    app = FastAPI(title="palatium-code-execute-runner", docs_url=None, redoc_url=None)
    sandbox: CodeSandboxRunnerPort = runner or DockerCodeSandboxRunner()

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/code-execute/run")
    async def run_job(body: _WireJob) -> dict[str, Any]:
        if code_sha256(body.source_text) != body.code_sha256:
            raise HTTPException(status_code=400, detail="code hash mismatch")
        with tempfile.TemporaryDirectory(prefix=f"palatium-ce-http-{body.job_id[:12]}-") as tmp:
            staged: list[tuple[str, str]] = []
            total = 0
            for item in body.input_files:
                name = Path(item.name).name
                if not name or name in {".", ".."}:
                    raise HTTPException(status_code=400, detail="invalid input name")
                try:
                    data = base64.b64decode(item.content_b64, validate=True)
                except Exception as exc:
                    raise HTTPException(status_code=400, detail="invalid content_b64") from exc
                total += len(data)
                if total > body.limits.max_artifact_bytes:
                    raise HTTPException(status_code=400, detail="input bytes exceed limit")
                path = Path(tmp) / name
                path.write_bytes(data)
                staged.append((name, str(path.resolve())))
            job = CodeExecuteJob(
                job_id=body.job_id,
                code_sha256=body.code_sha256,
                source_text=body.source_text,
                image_digest=body.image_digest,
                limits=body.limits,
                input_files=tuple(staged),
            )
            result: CodeExecuteResult = await sandbox.run(job)
            return result.model_dump(mode="json")

    return app


app = create_app()
