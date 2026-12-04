# src/palatium_ai/domain/code_execute/payload.py

"""Pending HITL payload for code_execute (TTL must match card TTL)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from palatium_ai.domain.code_execute.types import CodeExecuteLimits


class CodeExecutePendingPayload(BaseModel):
    """Stashed until approve; ``code_sha256`` must match source at execute time."""

    model_config = ConfigDict(frozen=True)

    task_id: str = Field(min_length=1, max_length=64)
    thread_id: str = Field(min_length=1, max_length=128)
    user_id: str = Field(min_length=1, max_length=128)
    org_id: str = Field(default="", max_length=128)
    source_text: str = Field(min_length=1, max_length=200_000)
    code_sha256: str = Field(min_length=64, max_length=64)
    attachment_ids: tuple[str, ...] = ()
    limits: CodeExecuteLimits = Field(default_factory=CodeExecuteLimits)
    image_digest: str = Field(min_length=1, max_length=256)
    #: Set after first successful enqueue so replayed approve does not re-run.
    fencing_job_id: str = Field(default="", max_length=64)
    #: Cached result JSON after first run (idempotent approve).
    result_json: str = Field(default="", max_length=2_000_000)
