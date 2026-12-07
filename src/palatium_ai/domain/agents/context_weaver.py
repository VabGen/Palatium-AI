# src/palatium_ai/domain/agents/context_weaver.py

"""Контракты агента ContextWeaver."""

from __future__ import annotations

from pydantic import BaseModel, Field

from palatium_ai.domain.mcp.models import ExecutionPlanBundle
from palatium_ai.domain.policies.types import (
    ANSWER_SOURCE_DEFAULT,
    ATTACHMENT_SCOPE_DEFAULT,
    FILE_REFERENCE_DEFAULT,
    GROUNDING_DEFAULT,
    RESPONSE_SHAPE_DEFAULT,
    AnswerSource,
    AttachmentScope,
    ComposerMode,
    FileReferenceKind,
    GroundingMode,
    ResolvedUncertaintyDisposition,
    ResponseShape,
)

from .context_packet import ContextPacket
from .contracts import TaskResult
from .intent import TaskKind
from .supervisor import WorkerRoute


class ContextWeaverInput(BaseModel):
    """Вход ContextWeaver агента."""

    model_config = {"frozen": True}

    task_id: str
    user_text: str = Field(min_length=1, max_length=32_000)
    task_kind: TaskKind
    route: WorkerRoute
    route_plan: str = Field(min_length=1)
    requires_mcp: bool
    candidate_capabilities: tuple[str, ...] = Field(default_factory=tuple)
    grounding: GroundingMode = Field(default=GROUNDING_DEFAULT)
    grounding_reason: str = Field(default="", max_length=500)
    # Presentation axis carried to the Formatter; never used by ExecutionPlanner.
    response_shape: ResponseShape = Field(default=RESPONSE_SHAPE_DEFAULT)
    # ``thread_file`` → planner binds platform.read_attachment (070); strategy is
    # seal (direct_tool_call) only for verbatim_extraction, else retrieve_then_reason.
    file_reference: FileReferenceKind = Field(default=FILE_REFERENCE_DEFAULT)
    #: Continuity world (ADR 0032 W3): reread only when ``thread_attachments``.
    answer_source: AnswerSource = Field(default=ANSWER_SOURCE_DEFAULT)
    # Plurality of a thread-file ask: ``all`` means "every file of this dialog", which
    # the worker expands into one read per file (resolved in code, never by the LLM).
    attachment_scope: AttachmentScope = Field(default=ATTACHMENT_SCOPE_DEFAULT)
    # True when this turn already carries fenced upload OCR/text (prefer reason_only).
    has_attachment_context: bool = False
    # Continuity trusts dialog prior for workers — prefer reason_only over search_knowledge.
    has_trusted_prior: bool = False
    #: Explicit composer chrome (mode pills); carried into ContextPacket / researcher tier.
    composer_mode: ComposerMode | None = None
    #: §4 resolved disposition from Intent (never raw unknown).
    uncertainty_disposition: ResolvedUncertaintyDisposition | None = None
    uncertainty_reason: str = Field(default="", max_length=128)


class ContextWeaverOutput(BaseModel):
    """Собранный контекст и execution plan для worker layer."""

    model_config = {"frozen": True}

    context_packet: ContextPacket
    execution_bundle: ExecutionPlanBundle
    available_capabilities: tuple[str, ...] = Field(default_factory=tuple)


class ContextWeaverTaskResult(TaskResult):
    """TaskResult с типизированным output для ContextWeaver."""

    output: ContextWeaverOutput | None = None
