# src/palatium_ai/domain/code_execute/ports.py

"""Port: sandbox runner lives outside the API process (ADR 0029)."""

from __future__ import annotations

from typing import Protocol

from palatium_ai.domain.code_execute.types import CodeExecuteJob, CodeExecuteResult


class CodeSandboxRunnerPort(Protocol):
    """Execute one Python job in an isolated one-shot environment."""

    async def run(self, job: CodeExecuteJob) -> CodeExecuteResult:
        """Run ``job`` and return a closed-set outcome (never raises for sandbox kills)."""
        ...
