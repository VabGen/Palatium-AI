# src/palatium_ai/application/services/turn_reasoning_audit.py

"""One structured ``agent.turn.reasoning`` record per turn (040, H1).

Answers "why did the assistant do that" from logs alone: which axes Intent and
Contextualizer produced, what Continuity/ClarificationGate decided, which memory and
attachments reached the context, and which HITL cards were minted. Memory texts are
never logged (PII, 060) — only tier/kind/score/confidence plus a short digest that
correlates with ``memory.entries`` without exposing content.
"""

from __future__ import annotations

import hashlib

from typing import TYPE_CHECKING

from palatium_ai.domain.attachments.citations import citation_refs_from_untrusted_context

if TYPE_CHECKING:
    from palatium_ai.application.orchestration.state import AgentGraphState
    from palatium_ai.domain.agents.formatter import FormatterTaskResult

_REASONING_MAX_CHARS = 400
_DIGEST_CHARS = 12


def turn_reasoning_fields(
    final_state: AgentGraphState,
    formatted: FormatterTaskResult,
    *,
    selected_strategy: str,
    response_shape: str,
) -> dict[str, object]:
    """Flat, PII-free fields for the per-turn reasoning audit event.

    ``response_shape`` is required, not defaulted: the artifact card is a client decision
    keyed on the declared form of the answer body, and a default would print a plausible
    ``auto`` for a caller that forgot the axis — the same silent-zero class this module
    removes (harness audit 2026-11-22, C3). One coercion owner (``ShapeRecipePolicy``)
    keeps the logged label inside the closed set.
    """
    from palatium_ai.domain.policies.shape import ShapeRecipePolicy

    fields: dict[str, object] = {
        "selected_strategy": selected_strategy,
        "response_shape": ShapeRecipePolicy.coerce(response_shape),
    }
    fields.update(_intent_fields(final_state))
    fields.update(_continuation_fields(final_state))
    fields.update(_routing_fields(final_state))
    fields["memory_hits"] = _memory_hits(final_state)
    untrusted = str(final_state.get("untrusted_context") or "")
    fields["attachment_refs"] = list(citation_refs_from_untrusted_context(untrusted))
    fields["hitl_cards"] = [card.purpose for card in formatted.hitl_cards]
    fields["formatter_status"] = formatted.status
    fields.update(_worker_fields(final_state))
    fields["address_formality"] = _address_formality_field(final_state)
    return fields


def _address_formality_field(state: AgentGraphState) -> str:
    """Registered «вы/ты» for this turn, or ``unset`` when nothing proved a form (C4).

    Read from the same ``TurnState`` the writer saw, so "why did the answer switch forms"
    is answerable from the turn record instead of from prose that is never logged (020).
    """
    turn_state = state.get("turn_state")
    if turn_state is None:
        return "unset"
    return turn_state.address_formality


def _worker_fields(state: AgentGraphState) -> dict[str, object]:
    """Worker fields read the measured ``WorkerResult``, never the transport status (I19).

    ``execution`` is a ``ResearcherTaskResult``: its ``status``/``worker_findings`` belong to
    AgentOutput and the analyst branch. Reading them here is what produced
    ``worker_status=success, worker_findings_count=0`` while the checkpoint held
    ``worker_result=None`` (H0 audit, T7/T8). ``unmeasured`` is a third state, not 0 (I7).

    Fields are read directly, not through ``getattr(obj, name, default)`` (C3): a default
    turns a renamed attribute into a plausible-looking measurement — the same silent zero
    this module exists to remove. A shape that is not the model must raise, not project.
    """
    execution = state.get("execution")
    if execution is None:
        return {
            "worker_kind": None,
            "worker_language": None,
            "worker_findings_count": None,
            "worker_status": "unmeasured",
            "worker_transport_status": None,
        }
    measured = execution.worker_result
    transport_status = execution.status
    if measured is None:
        return {
            "worker_kind": execution.worker_kind,
            "worker_language": execution.worker_language or None,
            "worker_findings_count": None,
            "worker_status": "unmeasured",
            "worker_transport_status": transport_status,
        }
    return {
        "worker_kind": execution.worker_kind,
        "worker_language": execution.worker_language or None,
        "worker_findings_count": len(measured.findings),
        "worker_status": measured.status,
        "worker_transport_status": transport_status,
    }


def _intent_fields(state: AgentGraphState) -> dict[str, object]:
    classification = state.get("classification")
    raw = classification.output if classification is not None else None
    if raw is None:
        return {"intent_task_kind": None, "intent_confidence": None, "intent_status": "missing"}
    return {
        "intent_task_kind": raw.task_kind,
        "intent_underspecification_kind": raw.underspecification_kind,
        "intent_requires_user_choice": raw.requires_user_choice,
        "intent_confidence": round(float(raw.confidence), 3),
        "intent_status": classification.status if classification is not None else "missing",
    }


def _continuation_fields(state: AgentGraphState) -> dict[str, object]:
    contextualization = state.get("contextualization")
    ctx = contextualization.output if contextualization is not None else None
    if ctx is None:
        return {"continuation_kind": None}
    return {
        "continuation_kind": ctx.continuation_kind,
        "refers_to_prior": ctx.refers_to_prior,
        # C11b: two axes, two names. The raw model claim and our derived "slot closed by a
        # completed HITL pick" are different facts; aliasing them made the log lie.
        "slot_filled_by_prior": ctx.slot_filled_by_prior,
        "choice_slot_filled": ctx.choice_slot_filled,
        "continuation_confidence": round(float(ctx.confidence), 3),
    }


def _routing_fields(state: AgentGraphState) -> dict[str, object]:
    routing = state.get("routing_intent")
    if routing is None:
        return {"task_kind": None}
    return {
        "task_kind": routing.task_kind,
        "underspecification_kind": routing.underspecification_kind,
        "requires_user_choice": routing.requires_user_choice,
        "trust_prior_for_workers": routing.trust_prior_for_workers,
        "suppress_intent_hitl": routing.suppress_intent_hitl,
        "has_prior_context": routing.prior_context is not None,
        "routing_reasoning": routing.reasoning[:_REASONING_MAX_CHARS],
    }


def _memory_hits(state: AgentGraphState) -> list[dict[str, object]]:
    recall = state.get("memory_recall")
    if recall is None:
        return []
    return [
        {
            "source": hit.source,
            "kind": hit.kind,
            "score": hit.score,
            "confidence": round(float(hit.confidence), 3),
            "digest": hashlib.sha256(hit.text.encode("utf-8")).hexdigest()[:_DIGEST_CHARS],
        }
        for hit in recall.hits
    ]
