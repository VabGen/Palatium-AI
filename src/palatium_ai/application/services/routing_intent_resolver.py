# src/palatium_ai/application/services/routing_intent_resolver.py

"""Apply ContinuityPolicy after intent classification (context_enricher axis)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.intent import IntentClassifierOutput
from palatium_ai.domain.policies import ContinuityPolicy, EffectiveRoutingIntent

if TYPE_CHECKING:
    from palatium_ai.domain.memory.contextualizer import ContextualizerOutput
    from palatium_ai.domain.memory.turns import DialogTurnWindow


def resolve_routing_intent(
    *,
    contextualizer: ContextualizerOutput | None,
    dialog: DialogTurnWindow | None,
    raw_intent: IntentClassifierOutput | None,
    has_turn_attachments: bool = False,
    user_text: str | None = None,
    thread_file_named: bool = False,
    has_thread_files: bool = False,
    session_org_id: str | None = None,
    has_sed_session: bool | None = None,
    active_goal: str | None = None,
) -> EffectiveRoutingIntent:
    """Single entry for continuity remap after IntentClassifier."""
    from palatium_ai.application.services.sed_session import resolve_has_sed_session

    sed_live = (
        bool(has_sed_session)
        if has_sed_session is not None
        else resolve_has_sed_session(org_id=session_org_id)
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=contextualizer,
        dialog=dialog,
        raw_intent=raw_intent,
        has_turn_attachments=has_turn_attachments,
        user_text=user_text,
        thread_file_named=thread_file_named,
        has_thread_files=has_thread_files,
        session_org_id=session_org_id,
        has_sed_session=sed_live,
        active_goal=active_goal,
    )
    # W4: one sample per Continuity resolve on the live graph path (ADR 0032).
    agent_metrics.record_answer_source(source=str(effective.answer_source))
    return effective
