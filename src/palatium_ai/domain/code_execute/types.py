# src/palatium_ai/domain/code_execute/types.py

"""Closed outcome set and job/result models for code execute (ADR 0029)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

CodeExecuteOutcome = Literal["ok", "timeout", "oom", "killed", "denied", "error"]

CODE_EXECUTE_OUTCOMES: frozenset[str] = frozenset({"ok", "timeout", "oom", "killed", "denied", "error"})


class CodeExecuteLimits(BaseModel):
    """Hard resource caps for one sandbox job (ADR 0029 defaults)."""

    model_config = ConfigDict(frozen=True)

    timeout_seconds: int = Field(default=10, ge=1, le=120)
    memory_mb: int = Field(default=512, ge=64, le=4096)
    cpus: float = Field(default=1.0, ge=0.1, le=4.0)
    pids_limit: int = Field(default=64, ge=8, le=256)
    max_stdout_bytes: int = Field(default=65_536, ge=1024, le=1_048_576)
    max_artifact_bytes: int = Field(default=2_097_152, ge=0, le=20_971_520)


class CodeExecuteArtifact(BaseModel):
    """Metadata for one output file from /work/out (no body in logs)."""

    model_config = ConfigDict(frozen=True)

    filename: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(ge=0)
    sha256: str = Field(min_length=64, max_length=64)
    content_type: str = Field(default="application/octet-stream", max_length=128)


class CodeExecuteJob(BaseModel):
    """Runner job: code + optional read-only input paths already staged for the box."""

    model_config = ConfigDict(frozen=True)

    job_id: str = Field(min_length=1, max_length=64)
    code_sha256: str = Field(min_length=64, max_length=64)
    source_text: str = Field(min_length=1, max_length=200_000)
    image_digest: str = Field(min_length=1, max_length=256)
    limits: CodeExecuteLimits = Field(default_factory=CodeExecuteLimits)
    #: Absolute host paths already copied for :ro mount under /work/in/<name>.
    input_files: tuple[tuple[str, str], ...] = Field(
        default=(),
        description="Pairs of (basename, host_path) for read-only inputs.",
    )


class CodeExecuteResult(BaseModel):
    """Sandbox result; stdout/stderr are untrusted and must be fenced before LLM use."""

    model_config = ConfigDict(frozen=True)

    job_id: str = Field(min_length=1, max_length=64)
    outcome: CodeExecuteOutcome
    exit_code: int | None = None
    duration_ms: int = Field(default=0, ge=0)
    stdout: str = Field(default="", max_length=1_048_576)
    stderr: str = Field(default="", max_length=1_048_576)
    artifacts: tuple[CodeExecuteArtifact, ...] = ()
    image_digest: str = Field(default="", max_length=256)
    denied_reason: str = Field(default="", max_length=256)
