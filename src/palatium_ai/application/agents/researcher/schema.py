# src/palatium_ai/application/agents/researcher/schema.py

"""Provider schema for the Researcher synthesis call (I9: ``json_schema`` + ``strict``).

Mirrors the ``Return ONLY valid JSON`` block of ``prompts.py``. ``ResearcherOutput`` is not
usable as the provider schema: it carries internal bookkeeping (``grounding_satisfied``,
``evidence_excerpt``, verified findings) that the model must never be asked to invent.

``findings`` is required and may be empty — an empty list is the honest "I could not ground
this" answer (I1/I3), so the schema must allow it rather than hide it behind a default.
"""

from __future__ import annotations

from pydantic import BaseModel

from palatium_ai.domain.agents.evidence import FindingKind


class ResearcherFindingWire(BaseModel):
    """One claim tied to the exact text that proves it."""

    claim: str
    quote: str
    kind: FindingKind


class ResearcherSynthesisWire(BaseModel):
    """Final answer plus its evidence proposals, before verification."""

    summary: str
    findings: tuple[ResearcherFindingWire, ...]
    confidence: float
    sources_used: tuple[str, ...]


__all__ = ["ResearcherFindingWire", "ResearcherSynthesisWire"]
