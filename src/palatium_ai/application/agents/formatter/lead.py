# src/palatium_ai/application/agents/formatter/lead.py

"""Early ``lead`` frame: what was understood, before any worker runs (A5).

The first thing a user saw on a document turn was the typing orb, and the first
*content* arrived minutes later as the final document. The lead frame closes that
silence with a deterministic sentence assembled from the intent that is already
classified — no model call, so it cannot become a second writer (I11) and cannot
delay the turn (040).

Only the user-facing copy lives here. Which sentence applies is a fixed table over
axes the classifier already chose, and the frame is emitted at most once per turn
(``TurnSseBridge.lead_emitted``).
"""

from __future__ import annotations

from palatium_ai.application.agents.formatter.messages import localized_message
from palatium_ai.application.services.turn_sse_bridge import get_turn_sse_bridge
from palatium_ai.domain.policies.types import (
    RESPONSE_SHAPE_DEFAULT,
    ResponseShape,
    TaskKind,
)

#: Kinds with no work to narrate: the answer *is* a card or a stored fact.
_SILENT_KINDS: frozenset[str] = frozenset(
    {"social_conversation", "identity_question", "clarification_needed", "capability_discovery"},
)

#: Kinds whose answer is composed by a worker; a generic lead is better than silence.
_GENERIC_KINDS: frozenset[str] = frozenset(
    {"knowledge_request", "multi_step_workflow", "tool_execution"},
)


def lead_key(
    *,
    task_kind: TaskKind | str,
    response_shape: ResponseShape | str = RESPONSE_SHAPE_DEFAULT,
    requires_mcp: bool = False,
    has_attachments: bool = False,
) -> str | None:
    """Which template describes this turn's work — ``None`` when there is nothing to say.

    Order is the specificity order: an explicit form names the work better than a tool
    route, and a tool route better than the presence of a file. The first match wins,
    so the sentence never contradicts the shape the user asked for.
    """
    if task_kind in _SILENT_KINDS:
        return None
    if response_shape == "comparison_table":
        return "lead_comparison"
    if response_shape == "plan":
        return "lead_plan"
    if requires_mcp:
        return "lead_search"
    if has_attachments:
        return "lead_document_analysis"
    if task_kind in _GENERIC_KINDS:
        return "lead_document_generic"
    return None


def emit_lead(
    *,
    task_kind: TaskKind | str,
    locale: str,
    response_shape: ResponseShape | str = RESPONSE_SHAPE_DEFAULT,
    requires_mcp: bool = False,
    has_attachments: bool = False,
    user_text: str = "",
) -> None:
    """Queue the ``lead`` frame when a streaming turn is bound; never paint it as an answer.

    The frame is *not* an ``answer_delta``: it is a status line, replaced by the document
    when the writer finishes. Marking it as an answer would open the SSE TTFT budget on
    text the user cannot keep.
    """
    bridge = get_turn_sse_bridge()
    if bridge is None or bridge.lead_emitted:
        # No streaming turn: the non-streaming path has no status line to fill.
        return
    key = lead_key(
        task_kind=task_kind,
        response_shape=response_shape,
        requires_mcp=requires_mcp,
        has_attachments=has_attachments,
    )
    if key is None:
        return
    text = localized_message(locale, key, user_text=user_text)
    if not text:
        return
    bridge.lead_emitted = True
    bridge.emit_nowait({"event": "lead", "text": text})


__all__ = ["emit_lead", "lead_key"]
