# src/palatium_ai/domain/types/intent.py

"""Контракт выхода IntentClassifier (055, Slice 5).

Живёт в ``domain.types``, а не в ``domain.agents``: политики (Continuity,
Clarification, Uncertainty, ComposerMode) читают этот контракт, и импорт через
пакет ``domain.agents`` тянул бы его eager-экспорты (историческая причина lazy
``__getattr__``). ``domain/agents/intent.py`` остаётся реэкспортом для старых
импортов; валидация/парсинг модели живут здесь же.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from .axes import (
    ATTACHMENT_FOCUS_DEFAULT,
    ATTACHMENT_KIND_DEFAULT,
    ATTACHMENT_SCOPE_DEFAULT,
    FILE_REFERENCE_DEFAULT,
    GROUNDING_DEFAULT,
    IDENTITY_ASK_AXIS_DEFAULT,
    MEMORY_MUTATION_DEFAULT,
    RESPONSE_SHAPE_DEFAULT,
    TASK_CLASS_DEFAULT,
    TRANSFORMATION_DEFAULT,
    AttachmentFocus,
    AttachmentKind,
    AttachmentScope,
    FileReferenceKind,
    GroundingMode,
    IdentityAskAxis,
    MemoryMutationKind,
    ResolvedUncertaintyDisposition,
    ResponseShape,
    TaskClass,
    TaskKind,
    TransformationKind,
    UnderspecificationKind,
)

__all__ = ["IntentClassifierOutput"]


class IntentClassifierOutput(BaseModel):
    """Структурированный результат классификации."""

    model_config = {"frozen": True}

    task_kind: TaskKind
    task_class: TaskClass = Field(
        default=TASK_CLASS_DEFAULT,
        description=(
            "What the person asks for as a work product (P9 C2), orthogonal to task_kind: "
            "extraction | retelling | analysis | legal_check | comparison | draft | "
            "transformation | edms_search | conversation | complaint | meta_question | "
            "general_task. Policy reads this axis, so a low-confidence label must stay "
            "general_task — the safe path verifies sources, it never refuses."
        ),
    )
    task_class_confidence: float = Field(
        default=0.0,
        description=(
            "Confidence in task_class alone. Below TASK_CLASS_MIN_CONFIDENCE the class is "
            "not used for a policy branch (safe general path)."
        ),
    )
    requires_mcp: bool
    requires_user_choice: bool = Field(
        default=False,
        description=(
            "True when the user must pick among exclusive alternatives "
            "(topic/type/option menu) before work proceeds — HITL cards, not a text list."
        ),
    )
    underspecification_kind: UnderspecificationKind = Field(
        default="none",
        description=(
            "none | open_text | discrete_choice. discrete_choice means a required "
            "parameter is missing and must be chosen from suggested alternatives "
            "via HITL cards before the main work runs."
        ),
    )
    candidate_capabilities: tuple[str, ...] = Field(default_factory=tuple)
    grounding: GroundingMode = Field(
        default=GROUNDING_DEFAULT,
        description=(
            "Need for external retrieval: required (cannot answer without user data), "
            "optional (try retrieve then degrade), none (reason without tools)."
        ),
    )
    grounding_reason: str = Field(
        default="",
        max_length=500,
        description="Brief rationale for grounding mode (not user-facing).",
    )
    transformation: TransformationKind = Field(
        default=TRANSFORMATION_DEFAULT,
        description=(
            "How to transform prior content when the ask is a format-continuation: "
            "restructure (layout/sections) vs expand/shorten/rewrite (content change). "
            "none when not a prior-transform ask."
        ),
    )
    response_shape: ResponseShape = Field(
        default=RESPONSE_SHAPE_DEFAULT,
        description=(
            "Form of the answer body: auto (formatter chooses), comparison_table, "
            "document_analysis, plan, prose. Set when the user names a form or the "
            "deliverable is unambiguously one of these; never for social/clarification."
        ),
    )
    file_reference: FileReferenceKind = Field(
        default=FILE_REFERENCE_DEFAULT,
        description=(
            "none | thread_file. 'thread_file' when the ask operates on a file already "
            "uploaded in this dialog (re-read it from storage) rather than on content "
            "fenced into the current turn. Identity is resolved in code, not by the model."
        ),
    )
    identity_ask_axis: IdentityAskAxis = Field(
        default=IDENTITY_ASK_AXIS_DEFAULT,
        description=(
            "none | user.preferred_name | user.location | user.locale | user.org. "
            "Which single profile slot an identity_question asks for. Must be none "
            "unless task_kind is identity_question; unlabeled / compound / broad "
            "«about me» stays none and Continuity routes to the living writer (I8)."
        ),
    )
    attachment_scope: AttachmentScope = Field(
        default=ATTACHMENT_SCOPE_DEFAULT,
        description=(
            "Which current-turn attachments the ask targets: auto (no explicit "
            "plurality), all (explicitly the whole set), single (one file in the "
            "singular). With several matching files, single mints a file-choice card "
            "before any worker runs."
        ),
    )
    attachment_kind: AttachmentKind = Field(
        default=ATTACHMENT_KIND_DEFAULT,
        description=(
            "Modality filter for the ask: any, image (picture/scan/OCR), document "
            "(pdf/docx/xlsx/text). Selection is deterministic in code, not by the LLM."
        ),
    )
    attachment_focus: AttachmentFocus = Field(
        default=ATTACHMENT_FOCUS_DEFAULT,
        description=(
            "current_uploads | none. 'none' when the ask explicitly is NOT about the "
            "files uploaded in this turn (chitchat, a question about the dialog, an "
            "explicit «не про файлы»). The fenced text is then withheld from every "
            "prompt so the answer cannot quote a document the user set aside."
        ),
    )
    memory_mutation: MemoryMutationKind = Field(
        default=MEMORY_MUTATION_DEFAULT,
        description=(
            "none | save | forget. Explicit ask to write/delete a memory entry "
            "(«запомни …», «забудь …»). Routed to the memory gate, never answered by a "
            "worker: the mutation only happens through a HITL-approved MCP call."
        ),
    )
    memory_text: str = Field(
        default="",
        max_length=2_000,
        description=(
            "Payload for memory_mutation: the atomic fact to store (save) or the "
            "subject to delete (forget), taken from the user's ask. Empty otherwise."
        ),
    )
    memory_key: str = Field(
        default="",
        max_length=64,
        description=(
            "Optional stable latin key hint for the memory entry (e.g. db_port) so a "
            "later correction updates the same entry instead of adding a second fact."
        ),
    )
    residual_ask: bool = Field(
        default=False,
        description=(
            "True when the same message also carries an answerable ask besides the "
            "memory command («запомни X. А ты кто?»). The mutation still stages its "
            "HITL card, and the pipeline answers the residual ask in the same turn — "
            "an execution must not silence the question next to it."
        ),
    )
    #: §4: attached post-LLM by UncertaintyPolicy.for_pipeline (never raw ``unknown``).
    #: Conducts Intent → ContextPacket → Formatter/Critic; not invented by the model.
    uncertainty_disposition: ResolvedUncertaintyDisposition | None = Field(
        default=None,
        description=(
            "Resolved incomplete-input disposition from UncertaintyPolicy. "
            "None until the orchestrator attaches it; never raw residual unknown."
        ),
    )
    #: Machine reason from UncertaintyDecision (Critic justifies honest_refusal with this).
    uncertainty_reason: str = Field(default="", max_length=128)
    confidence: float = Field(ge=0.0, le=1.0)
    reasoning: str = Field(min_length=1)
