# src/palatium_ai/application/agents/memory_keeper/config.py

"""MemoryKeeper AgentConfig (030)."""

from palatium_ai.domain.agents.agent_config import AgentConfig

# Persist is owned by MemoryFactPersistenceService → MCP save_memory after the agent
# (060 extract ⊥ agent MCP). The agent itself never calls tools.
#
# Tier is a cost decision made from measurement, not taste: H0 (docs/audit/
# harness-audit-2026-11-20.md) showed memory_keeper on `frontier` spending $2.28/day —
# ≈4× researcher + critic + formatter together — for a mechanical transcript→facts
# extraction whose output is already pinned by a json_schema and checked by ``verify``.
# `mid` (abstract `standard`) derives `reasoning_effort=medium` through
# ReasoningEffortPolicy, so the depth dial stays policy-owned rather than an override here.
# Guard: tests/unit/test_memory_keeper_tier_policy.py ("я геннадий" → load_profile slot).
MEMORY_KEEPER_CONFIG = AgentConfig(
    name="memory_keeper",
    role="memory_keeper",
    model_tier="mid",
    temperature=0.0,
    allowed_tools=(),
    timeout_seconds=120,
    max_retries=2,
    confidence_threshold=0.7,
)

MAX_EXISTING_MEMORIES = 20
MEMORY_KINDS = frozenset({"preference", "fact", "incident", "episode"})
#: Extractor-only sharing tiers (S-06): ``org`` is a promote/HITL decision (ADR 0013).
#: Keeping it out of this set is what stops a transcript from minting org-wide memory.
MEMORY_SCOPES = frozenset({"user", "thread"})
#: Evidence gate floor. A shorter span ("yes", "таблицы") matches by accident and would
#: turn the gate into a rubber stamp; 12 normalised chars is the smallest sentence-like
#: citation the extractor is asked to produce.
MIN_EVIDENCE_QUOTE_CHARS = 12
#: TTL is deliberately not a knob here: extract writes ``trust="inferred"`` and
#: ``RetentionPolicy.memory_ttl_days`` caps it at ``RetentionWindows.memory_inferred_days``
#: (ADR 0003/0008). A second clock in the extractor would drift from retention.
