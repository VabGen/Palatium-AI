# src/palatium_ai/application/agents/intent_classifier/schema.py

"""Provider schema for IntentClassifier (I9: ``json_schema`` + ``strict``).

This model is the *provider contract*, not the response validator. It mirrors the final
``Respond ONLY with valid JSON`` block of ``prompts.py`` so the provider enforces the same
shape the prompt asks for. The tolerant parser (``parsing.py``) stays the single validator:
it still defaults, coerces and down-labels, because a provider-side schema does not make a
semantically wrong label impossible (030.8).

Do not add numeric bounds here. Strict mode accepts a narrow keyword subset, and a rejected
schema becomes ``StructuredOutputUnsupportedError`` — a capability outage — while range
checking is already the parser's job.
"""

from __future__ import annotations

from pydantic import BaseModel

from palatium_ai.domain.policies.types import (
    AttachmentFocus,
    AttachmentKind,
    AttachmentScope,
    FileReferenceKind,
    GroundingMode,
    IdentityAskAxisKind,
    MemoryMutationKind,
    ResponseShape,
    TaskClass,
    TaskKind,
    TransformationKind,
    UnderspecificationKind,
)


class IntentClassificationWire(BaseModel):
    """One classifier reply; field set and order follow the prompt's JSON block."""

    task_kind: TaskKind
    task_class: TaskClass
    task_class_confidence: float
    requires_mcp: bool
    requires_user_choice: bool
    underspecification_kind: UnderspecificationKind
    candidate_capabilities: tuple[str, ...]
    grounding: GroundingMode
    grounding_reason: str
    transformation: TransformationKind
    file_reference: FileReferenceKind
    identity_ask_axis: IdentityAskAxisKind
    attachment_scope: AttachmentScope
    attachment_kind: AttachmentKind
    attachment_focus: AttachmentFocus
    response_shape: ResponseShape
    memory_mutation: MemoryMutationKind
    memory_text: str
    memory_key: str
    residual_ask: bool
    confidence: float
    reasoning: str


__all__ = ["IntentClassificationWire"]
