"""I8 — a question about the user is answered from the facts store, never from the persona.

Spec: ``docs/specs/SPEC-005.md`` §4. The production defect: the assistant answered "Меня зовут
Palatium AI" to "как меня зовут?" — the persona of the assistant leaked into a statement
about the user. Facts live in ``memory.entries``; ``ProfileFact`` is a read projection of them.
"""

from __future__ import annotations

import inspect

from typing import Any

from tests.support.invariants import require_module

_SPEC = "SPEC-005 §4"
_FACTS = "palatium_ai.domain.memory.profile_facts"
_RECALL = "palatium_ai.application.services.memory_recall"


def test_profile_fact_is_a_projection_with_explicit_trust() -> None:
    module: Any = require_module(_FACTS, symbol="ProfileFact", spec=_SPEC)
    fact = module.ProfileFact(
        entry_key="user.preferred_name",
        kind="preference",
        text="Обращаться: Геннадий",
        value="Геннадий",
        user_id="user-1",
        origin="user_hitl",
        trust="verified",
        confidence=1.0,
        importance=1.0,
    )
    assert fact.entry_key == "user.preferred_name"
    assert (fact.origin, fact.trust) == ("user_hitl", "verified")


def test_profile_lookup_is_deterministic_and_precedes_any_llm() -> None:
    """The lookup must be a plain async call: no LLM port may appear in its signature."""
    module: Any = require_module(_RECALL, symbol="load_profile", spec=_SPEC)
    assert inspect.iscoroutinefunction(module.load_profile), "I8: load_profile must be async"
    parameters = inspect.signature(module.load_profile).parameters
    assert "llm" not in parameters, (
        "I8: the profile lookup answers a question about the user from facts; an LLM in the "
        "signature re-opens the door to persona-generated answers"
    )
