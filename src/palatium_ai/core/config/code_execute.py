# src/palatium_ai/core/config/code_execute.py

"""Code-execute sandbox settings (ADR 0029). Fail-closed: enabled defaults false."""

from __future__ import annotations

from pydantic import Field, field_validator

from palatium_ai.core.config.base import BaseConfig


class CodeExecuteConfig(BaseConfig):
    """Env-backed knobs for HITL-bound Python Run."""

    enabled: bool = Field(default=False, validation_alias="CODE_EXECUTE_ENABLED")
    image_digest: str = Field(
        # No ``name:tag`` colon — argument_policy treats ``scheme:`` as URI (020).
        default="palatium-code-execute-dev",
        min_length=1,
        max_length=256,
        validation_alias="CODE_EXECUTE_IMAGE_DIGEST",
    )
    timeout_seconds: int = Field(default=10, ge=1, le=120, validation_alias="CODE_EXECUTE_TIMEOUT_SECONDS")
    memory_mb: int = Field(default=512, ge=64, le=4096, validation_alias="CODE_EXECUTE_MEMORY_MB")
    cpus: float = Field(default=1.0, ge=0.1, le=4.0, validation_alias="CODE_EXECUTE_CPUS")
    pids_limit: int = Field(default=64, ge=8, le=256, validation_alias="CODE_EXECUTE_PIDS_LIMIT")
    max_stdout_bytes: int = Field(default=65_536, ge=1024, le=1_048_576, validation_alias="CODE_EXECUTE_MAX_STDOUT_BYTES")
    max_artifact_bytes: int = Field(
        default=2_097_152,
        ge=0,
        le=20_971_520,
        validation_alias="CODE_EXECUTE_MAX_ARTIFACT_BYTES",
    )
    hitl_ttl_seconds: int = Field(default=300, ge=60, le=1800, validation_alias="CODE_EXECUTE_HITL_TTL_SECONDS")
    runner_url: str = Field(
        default="",
        max_length=512,
        validation_alias="CODE_EXECUTE_RUNNER_URL",
        description="Empty = in-process denied/fake path; set for remote runner HTTP.",
    )
    max_concurrent: int = Field(default=2, ge=1, le=32, validation_alias="CODE_EXECUTE_MAX_CONCURRENT")

    @field_validator("image_digest")
    @classmethod
    def _strip_digest(cls, value: str) -> str:
        text = value.strip()
        if not text:
            msg = "CODE_EXECUTE_IMAGE_DIGEST must be non-empty"
            raise ValueError(msg)
        return text
