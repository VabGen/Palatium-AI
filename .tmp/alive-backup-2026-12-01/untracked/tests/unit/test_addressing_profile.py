# tests/unit/test_addressing_profile.py

"""Addressing extract → canonical preferred_name value (D4 bridge)."""

from __future__ import annotations

from palatium_ai.domain.agents.memory_keeper import MemoryFactCandidate
from palatium_ai.domain.memory.addressing_profile import preferred_name_from_addressing_fact


def test_addressing_evidence_quote_yields_name() -> None:
    fact = MemoryFactCandidate(
        text="User prefers to be called Alex",
        kind="preference",
        confidence=0.9,
        evidence_quote="Call me Alex",
        key_hint="addressing",
    )
    assert preferred_name_from_addressing_fact(fact) == "Alex"


def test_non_addressing_hint_is_ignored() -> None:
    fact = MemoryFactCandidate(
        text="dark mode",
        kind="preference",
        confidence=0.8,
        evidence_quote="I prefer dark mode",
        key_hint="ui_theme",
    )
    assert preferred_name_from_addressing_fact(fact) is None
