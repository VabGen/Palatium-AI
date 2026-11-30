# tests/unit/test_memory_keeper_tier_policy.py

"""H0.5 guard: the memory_keeper cost tier is policy-owned and fact extraction survives it.

H0 measured memory_keeper on the frontier tier at $2.28/day in the Redis day bucket —
≈4× researcher + critic + formatter together — while its own success contract is a
json_schema-bound transcript→facts extraction. The tier was moved to `mid` (abstract
`standard`, effort derived as `medium` by ReasoningEffortPolicy). These tests pin the
decision so a later edit cannot silently put it back on the most expensive tier, and pin
that the identity fact ("я геннадий") still travels from extraction to `load_profile`
(I8: the answer about the user comes from the fact store, not from a model).
"""

from __future__ import annotations

import json

import pytest

from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.agents.memory_keeper import MEMORY_KEEPER_CONFIG, MemoryKeeperAgent
from palatium_ai.application.orchestration.agent_bridge import memory_keeper_to_agent_input
from palatium_ai.application.services.memory_recall import load_profile
from palatium_ai.core.types.model_registry import abstract_tier_for
from palatium_ai.domain.agents.memory_keeper import MemoryKeeperInput
from palatium_ai.domain.memory.namespaces import user_namespace
from palatium_ai.domain.memory.profile_facts import profile_entry_key
from palatium_ai.domain.policies.reasoning_effort import ReasoningEffortPolicy
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort
from tests.conftest import FakeLLMPort

_USER = "user-tier-guard"
# Production shape: ``build_extract_excerpt`` renders ``role: content`` per turn, and the
# evidence gate only reads ``user:`` segments (S-06).
_INTRO = "user: привет меня зовут геннадий а тебя как?"


def test_memory_keeper_runs_on_the_policy_tier_not_frontier() -> None:
    """H0 (§T1) cost fact → a cheaper tier, with effort still derived by policy."""
    assert abstract_tier_for(MEMORY_KEEPER_CONFIG.model_tier) == "standard"
    # No literal effort override in the agent config: the dial stays policy-owned.
    assert MEMORY_KEEPER_CONFIG.reasoning_effort is None
    assert ReasoningEffortPolicy.for_model_tier(MEMORY_KEEPER_CONFIG.model_tier) == "medium"


@pytest.mark.asyncio()
async def test_identity_fact_is_extracted_on_the_cheaper_tier() -> None:
    payload = {
        "facts": [
            {
                "text": "Пользователя зовут Геннадий",
                "kind": "fact",
                "scope": "user",
                "confidence": 0.95,
                "evidence_quote": "меня зовут геннадий",
                "source_role": "user",
                "key_hint": "preferred-name",
            }
        ],
        "reasoning": "user introduced themselves",
    }
    llm = FakeLLMPort(json.dumps(payload, ensure_ascii=False))
    agent = MemoryKeeperAgent(Harness(llm=llm), MEMORY_KEEPER_CONFIG)
    task = MemoryKeeperInput(task_id="task-tier-guard", thread_id="th-tier-guard", transcript_excerpt=_INTRO)

    output = await agent.run(
        memory_keeper_to_agent_input(task, trace_id="extract-th-tier-guard", thread_id="th-tier-guard"),
    )

    assert output.status == "success"
    assert output.output is not None
    assert any("геннадий" in fact.text.casefold() for fact in output.output.facts)
    # The extractor still asks the provider for a strict schema, not free text (I9).
    assert llm.last_kwargs["response_format"] == "json_schema"
    assert llm.last_kwargs["response_model"] is not None


@pytest.mark.asyncio()
async def test_profile_slot_is_still_readable_after_the_tier_change() -> None:
    """The read model the identity answer depends on is unchanged by the tier edit."""
    port = InMemoryMemoryPort()
    await port.put(
        namespace=user_namespace(_USER),
        # D4: the profile read asks for ``profile:<slot>`` — a derived key is not the fact.
        key=profile_entry_key("user.preferred_name"),
        value={
            "text": "Обращаться: Геннадий",
            "kind": "fact",
            "value": "Геннадий",
            "profile_slot": "user.preferred_name",
            "user_id": _USER,
            "origin": "user_hitl",
            "trust": "verified",
            "confidence": 1.0,
        },
    )

    projection = await load_profile(port, user_id=_USER)

    assert projection.usable_name == "Геннадий"
