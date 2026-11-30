# src/palatium_ai/application/agents/context_enricher/continuation/schema.py

"""Provider schema for the Contextualizer (I9: ``json_schema`` + ``strict``).

Mirrors the ``Return ONLY JSON`` block of ``prompts.py``. ``slot_filled_by_prior`` is the
model's field; ``ContextualizerOutput.choice_slot_filled`` is our derived field — that
difference is exactly why the wire schema is not the domain output.
"""

from __future__ import annotations

from pydantic import BaseModel

from palatium_ai.domain.policies.types import ContinuationKind


class ContinuationWire(BaseModel):
    """One contextualizer reply (``prior_assistant_excerpt`` is explicit ``null``)."""

    rewritten_query: str
    continuation_kind: ContinuationKind
    confidence: float
    refers_to_prior: bool
    slot_filled_by_prior: bool
    prior_assistant_excerpt: str | None
    reasoning: str


__all__ = ["ContinuationWire"]
