# src/palatium_ai/domain/ports/input_screen.py

"""Port for the semantic input screen (P3): untrusted text -> bounded verdict.

The port exists so the attachment pipeline depends on the *decision boundary*, not
on an LLM adapter: unit tests substitute a fake screen, production wires the
model-backed implementation, and a deployment without a model simply passes
``None`` (the deterministic regex gate stays in place).
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from palatium_ai.domain.policies.input_screen import ScreenVerdict


@runtime_checkable
class InputScreenPort(Protocol):
    """Classifies extracted attachment text for embedded assistant instructions."""

    async def screen(self, text: str) -> ScreenVerdict:
        """Return one verdict; never raise (failures come back as ``screen_error``)."""
        ...


__all__ = ["InputScreenPort"]
