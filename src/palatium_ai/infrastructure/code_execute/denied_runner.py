# src/palatium_ai/infrastructure/code_execute/denied_runner.py

"""Fail-closed runner when CODE_EXECUTE_ENABLED is false (ADR 0029)."""

from __future__ import annotations

from palatium_ai.domain.code_execute.types import CodeExecuteJob, CodeExecuteResult


class DeniedCodeSandboxRunner:
    """Never starts a container — kill-switch / default-off path."""

    async def run(self, job: CodeExecuteJob) -> CodeExecuteResult:
        return CodeExecuteResult(
            job_id=job.job_id,
            outcome="denied",
            duration_ms=0,
            image_digest=job.image_digest,
            denied_reason="code_execute_disabled",
        )
