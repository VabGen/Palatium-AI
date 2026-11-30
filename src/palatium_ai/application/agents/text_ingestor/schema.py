# src/palatium_ai/application/agents/text_ingestor/schema.py

"""Provider schema for TextIngestor's context-prefix stage (I9).

The prompt asks for ``{"prefixes": ["...", ...]}`` — one prefix per chunk, in order. The
count is checked by ``parse_context_prefixes`` after the call; a strict schema can express
the shape but not "same length as the input", so the parser keeps that rule.
"""

from __future__ import annotations

from pydantic import BaseModel


class ContextPrefixesWire(BaseModel):
    """One prefix per chunk, in the input order."""

    prefixes: tuple[str, ...]


__all__ = ["ContextPrefixesWire"]
