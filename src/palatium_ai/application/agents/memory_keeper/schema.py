# src/palatium_ai/application/agents/memory_keeper/schema.py

"""Provider schema for the MemoryKeeper extractor (I9: ``json_schema`` + ``strict``).

Mirrors the ``Return ONLY JSON`` block of ``prompts.py``. Two axes are narrower here than
in the domain on purpose (S-06):

* ``scope`` — the extractor may only emit ``user``/``thread``. ``org`` is a sharing
  decision with its own audited path (promote + HITL, ADR 0013), not something a
  sleep-time model may mint from a transcript. The domain ``MemoryScope`` keeps ``org``
  for ``save_memory``; rejecting it here does not narrow that tool.
* ``evidence_quote`` — every fact must cite a verbatim span of a ``user`` turn. The
  provider contract asks for it, and the parser checks it against the excerpt instead of
  trusting ``confidence``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from palatium_ai.domain.agents.memory_keeper import MemoryKind

#: Extractor-only sharing tiers (S-06). Not the domain ``MemoryScope``: ``org`` is absent.
ExtractorScope = Literal["user", "thread"]


class MemoryFactWire(BaseModel):
    """One durable candidate exactly as the prompt describes it."""

    text: str
    kind: MemoryKind
    scope: ExtractorScope
    confidence: float
    #: Verbatim user words that support ``text``; verified against the excerpt, never
    #: treated as proof by itself.
    evidence_quote: str
    #: The only role the extractor may cite. A paraphrase of the assistant is not evidence.
    source_role: Literal["user"] = "user"
    key_hint: str | None


class MemoryCandidatesWire(BaseModel):
    """Extractor reply: an empty ``facts`` list is the honest "nothing durable" answer."""

    facts: tuple[MemoryFactWire, ...]
    reasoning: str


__all__ = ["ExtractorScope", "MemoryCandidatesWire", "MemoryFactWire"]
