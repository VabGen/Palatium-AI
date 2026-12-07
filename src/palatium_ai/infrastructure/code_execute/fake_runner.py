# src/palatium_ai/infrastructure/code_execute/fake_runner.py

"""Deterministic runner for unit/integration tests (no host Docker required)."""

from __future__ import annotations

import ast
import time

from palatium_ai.domain.code_execute.isolation import docker_create_kwargs
from palatium_ai.domain.code_execute.types import CodeExecuteJob, CodeExecuteResult


class FakeCodeSandboxRunner:
    """Validates isolation kwargs and optionally interprets safe AST literals for tests.

    Does **not** ``exec`` arbitrary user code. Scripted outcomes via ``scripted`` map
    keyed by ``code_sha256``; unknown jobs return ``error``.
    """

    def __init__(self) -> None:
        self.scripted: dict[str, CodeExecuteResult] = {}
        self.last_create_kwargs: dict[str, object] | None = None

    async def run(self, job: CodeExecuteJob) -> CodeExecuteResult:
        started = time.perf_counter()
        # Prove the isolation contract is applied before any "execution".
        self.last_create_kwargs = docker_create_kwargs(
            image=job.image_digest,
            limits=job.limits,
            binds=tuple(f"{host}:/work/in/{name}:ro" for name, host in job.input_files),
        )
        if "docker.sock" in str(self.last_create_kwargs).lower():
            return CodeExecuteResult(
                job_id=job.job_id,
                outcome="denied",
                duration_ms=int((time.perf_counter() - started) * 1000),
                image_digest=job.image_digest,
                denied_reason="docker_sock_forbidden",
            )
        if job.code_sha256 in self.scripted:
            scripted = self.scripted[job.code_sha256]
            return scripted.model_copy(update={"job_id": job.job_id, "image_digest": job.image_digest})

        # Safe subset: only AST-eval of literal expressions for smoke (print of constants).
        try:
            tree = ast.parse(job.source_text, mode="exec")
        except SyntaxError as exc:
            return CodeExecuteResult(
                job_id=job.job_id,
                outcome="error",
                exit_code=1,
                duration_ms=int((time.perf_counter() - started) * 1000),
                stderr=f"SyntaxError: {exc.msg}",
                image_digest=job.image_digest,
            )
        if not _is_literal_print_module(tree):
            return CodeExecuteResult(
                job_id=job.job_id,
                outcome="error",
                exit_code=1,
                duration_ms=int((time.perf_counter() - started) * 1000),
                stderr="fake_runner: only literal print() scripts are simulated",
                image_digest=job.image_digest,
            )
        lines: list[str] = []
        for node in tree.body:
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                lines.extend(str(ast.literal_eval(arg)) for arg in node.value.args)
        stdout = "\n".join(lines)
        if len(stdout.encode("utf-8")) > job.limits.max_stdout_bytes:
            stdout = stdout.encode("utf-8")[: job.limits.max_stdout_bytes].decode("utf-8", errors="ignore")
        return CodeExecuteResult(
            job_id=job.job_id,
            outcome="ok",
            exit_code=0,
            duration_ms=int((time.perf_counter() - started) * 1000),
            stdout=stdout,
            image_digest=job.image_digest,
        )


def _is_literal_print_module(tree: ast.AST) -> bool:
    if not isinstance(tree, ast.Module):
        return False
    for node in tree.body:
        if not isinstance(node, ast.Expr):
            return False
        call = node.value
        if not isinstance(call, ast.Call):
            return False
        if not isinstance(call.func, ast.Name) or call.func.id != "print":
            return False
        for arg in call.args:
            try:
                ast.literal_eval(arg)
            except ValueError, TypeError:
                return False
    return True
