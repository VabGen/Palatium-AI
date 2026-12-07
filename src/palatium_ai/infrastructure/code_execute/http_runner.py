# src/palatium_ai/infrastructure/code_execute/http_runner.py

"""Remote HTTP sandbox runner client (CODE_EXECUTE_RUNNER_URL, ADR 0029)."""

from __future__ import annotations

import base64
import time

from pathlib import Path

import httpx

from palatium_ai.core.logging import get_logger
from palatium_ai.domain.code_execute.types import CodeExecuteJob, CodeExecuteResult

logger = get_logger(__name__)

_RUN_PATH = "/v1/code-execute/run"


class HttpCodeSandboxRunner:
    """POST a job to a remote runner that owns Docker; never mounts docker.sock locally."""

    def __init__(self, *, base_url: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        url = base_url.strip().rstrip("/")
        if not url:
            msg = "CODE_EXECUTE_RUNNER_URL must be non-empty"
            raise ValueError(msg)
        self._base_url = url
        self._transport = transport

    async def run(self, job: CodeExecuteJob) -> CodeExecuteResult:
        started = time.perf_counter()
        try:
            body = _job_to_wire(job)
        except OSError as exc:
            return CodeExecuteResult(
                job_id=job.job_id,
                outcome="error",
                duration_ms=int((time.perf_counter() - started) * 1000),
                stderr=f"failed to read staged inputs: {exc}"[: job.limits.max_stdout_bytes],
                image_digest=job.image_digest,
            )

        timeout = httpx.Timeout(job.limits.timeout_seconds + 15.0, connect=5.0)
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url,
                timeout=timeout,
                transport=self._transport,
            ) as client:
                response = await client.post(_RUN_PATH, json=body)
        except httpx.TimeoutException:
            return CodeExecuteResult(
                job_id=job.job_id,
                outcome="timeout",
                duration_ms=int((time.perf_counter() - started) * 1000),
                image_digest=job.image_digest,
            )
        except httpx.HTTPError as exc:
            logger.warning(
                "code_execute.http_runner_transport",
                error=type(exc).__name__,
                detail=str(exc)[:200],
            )
            return CodeExecuteResult(
                job_id=job.job_id,
                outcome="error",
                duration_ms=int((time.perf_counter() - started) * 1000),
                stderr=f"runner transport error: {type(exc).__name__}"[: job.limits.max_stdout_bytes],
                image_digest=job.image_digest,
            )

        if response.status_code >= 400:
            return CodeExecuteResult(
                job_id=job.job_id,
                outcome="error",
                duration_ms=int((time.perf_counter() - started) * 1000),
                stderr=response.text[: job.limits.max_stdout_bytes],
                image_digest=job.image_digest,
            )
        try:
            return CodeExecuteResult.model_validate(response.json())
        except (ValueError, TypeError) as exc:
            return CodeExecuteResult(
                job_id=job.job_id,
                outcome="error",
                duration_ms=int((time.perf_counter() - started) * 1000),
                stderr=f"invalid runner response: {exc}"[: job.limits.max_stdout_bytes],
                image_digest=job.image_digest,
            )


def _job_to_wire(job: CodeExecuteJob) -> dict[str, object]:
    inputs: list[dict[str, str]] = []
    for name, host_path in job.input_files:
        data = Path(host_path).read_bytes()
        inputs.append(
            {
                "name": name,
                "content_b64": base64.b64encode(data).decode("ascii"),
            }
        )
    return {
        "job_id": job.job_id,
        "code_sha256": job.code_sha256,
        "source_text": job.source_text,
        "image_digest": job.image_digest,
        "limits": job.limits.model_dump(mode="json"),
        "input_files": inputs,
    }
