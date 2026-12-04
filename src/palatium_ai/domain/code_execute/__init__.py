# src/palatium_ai/domain/code_execute/__init__.py

"""Domain types for HITL-bound Python sandbox execution (ADR 0029)."""

from palatium_ai.domain.code_execute.hashing import code_sha256
from palatium_ai.domain.code_execute.payload import CodeExecutePendingPayload
from palatium_ai.domain.code_execute.ports import CodeSandboxRunnerPort
from palatium_ai.domain.code_execute.staging import AttachmentOwnerGate, AttachmentStagingPort
from palatium_ai.domain.code_execute.types import (
    CODE_EXECUTE_OUTCOMES,
    CodeExecuteArtifact,
    CodeExecuteJob,
    CodeExecuteLimits,
    CodeExecuteOutcome,
    CodeExecuteResult,
)

__all__ = [
    "CODE_EXECUTE_OUTCOMES",
    "AttachmentOwnerGate",
    "AttachmentStagingPort",
    "CodeExecuteArtifact",
    "CodeExecuteJob",
    "CodeExecuteLimits",
    "CodeExecuteOutcome",
    "CodeExecutePendingPayload",
    "CodeExecuteResult",
    "CodeSandboxRunnerPort",
    "code_sha256",
]
