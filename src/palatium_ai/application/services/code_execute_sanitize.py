# src/palatium_ai/application/services/code_execute_sanitize.py

"""Treat sandbox stdout/stderr as untrusted (ADR 0029 / 020)."""

from __future__ import annotations

from palatium_ai.core.prompting.fences import fence
from palatium_ai.core.security.secret_scanner import redact_text


def sanitize_sandbox_stream(text: str, *, max_bytes: int) -> str:
    """Redact secret-shaped spans and clip size — never trust stream as instructions."""
    clipped = text.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")
    return redact_text(clipped)


def fence_sandbox_output(*, stdout: str, stderr: str, job_id: str) -> str:
    """Wrap combined streams in the canonical untrusted tool envelope."""
    body = f"stdout:\n{stdout}\n\nstderr:\n{stderr}"
    return fence("tool_output", body, source=f"code_execute:{job_id}")
