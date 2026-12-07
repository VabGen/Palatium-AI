# src/palatium_ai/application/agents/formatter/config.py

"""Formatter AgentConfig + payload/completion budgets (030, 065)."""

from __future__ import annotations

from palatium_ai.core.types.model_registry import AbstractModelTier, context_limit_tokens
from palatium_ai.domain.agents.agent_config import AgentConfig
from palatium_ai.domain.policies.types import FormatterStyleHint as FormatterStyleHint  # explicit re-export (010)
from palatium_ai.domain.policies.writer_tier import WriterTierPolicy

FORMATTER_CONFIG = AgentConfig(
    name="formatter",
    role="formatter",
    model_tier="small",
    temperature=0.0,
    allowed_tools=(),
    timeout_seconds=60,
    max_retries=3,
    confidence_threshold=0.7,
)


def formatter_llm_config(
    config: AgentConfig,
    *,
    abstract_tier: AbstractModelTier | str | None,
    enabled: bool,
) -> AgentConfig:
    """Copy of agent config with runtime tier from ``WriterTierPolicy`` (ADR 0028 / B)."""
    decision = WriterTierPolicy.decide(
        abstract_tier=abstract_tier,
        enabled=enabled,
        fallback_tier=config.model_tier,
    )
    if decision.model_tier == config.model_tier:
        return config
    return config.model_copy(update={"model_tier": decision.model_tier})


MIN_PIPELINE_CONFIDENCE = 0.7
REVIEW_CONFIDENCE_CAP = 0.5
LOCALE_REPAIR_ATTEMPTS = 2
# Schema (Markdown→ContentDocument) repair is cheaper than a lost answer: a single
# attempt left long answers truncated when the second draft also failed to parse.
FORMATTER_SCHEMA_REPAIR_ATTEMPTS = 3
# Absolute wall-clock ceiling for one Formatter turn (C23). The nested budgets multiply:
# 3 parse attempts + 3 schema repairs + 2 locale repairs, each call with
# ``FORMATTER_CONFIG.max_retries=3`` and ``timeout_seconds=60`` — the worst case ran for
# minutes, and only the hop budget could stop it. The deadline is measured from turn
# start and checked *before starting another* LLM call: an answer already underway is
# never cut off, repairs are what gets dropped (same contract as ``hop_skip_repairs``).
FORMATTER_TURN_DEADLINE_SECONDS = 90.0

# Progressive disclosure budgets (065) — never dump researcher/critic state.
FORMATTER_SOURCE_MAX_CHARS = 8_000
#: Legacy char ceiling kept for non-writer call sites / golden pins. Writer history
#: uses ``FORMATTER_DIALOG_MAX_TOKENS`` + compaction (I23 / ADR 0028).
FORMATTER_DIALOG_MAX_CHARS = 2_000
#: Writer dialog budget from the model registry (065): ~1/32 of the tier context,
#: floored so a short exchange always fits. Overflow is extractive compaction, not a
#: silent drop of early turns (I23).
FORMATTER_DIALOG_MAX_TOKENS = max(500, context_limit_tokens(model_tier=FORMATTER_CONFIG.model_tier) // 32)
# Attachment fences only when there is no worker final_text (format_only / social+file).
FORMATTER_ATTACHMENT_MAX_CHARS = 6_000
FORMATTER_FAST_PATH_CONFIDENCE = 0.85
# The writer's own last answer, re-shown on a spoken turn: enough to see that the thread
# is already open, small enough never to crowd out the user's asks. A longer answer is
# elided with a measured marker (same norm as ``FORMATTER_SOURCE_MAX_CHARS``), never
# dropped: a dropped answer is exactly the blindness that made turn 2 re-greet (20/20).
FORMATTER_SOCIAL_PRIOR_MAX_CHARS = 600
#: When a newer user ask follows the last assistant replica, only a short
#: statement may stay as thread state (address ack). Longer prior is an agenda
#: (clarification / multi-step ask). Structural budget — not a punctuation scan (055).
#: Sized for a spoken address line («Понял, ….»), below shipped clarify prompts.
FORMATTER_SOCIAL_PRIOR_ACK_MAX_CHARS = 48
# Structure-free prose at or under this size is shown as-is (no Formatter LLM).
# Headings, lists, fences, and title lines still go through the LLM.
FORMATTER_PASSTHROUGH_MAX_CHARS = 600

# ContentDocument JSON needs headroom; the ceiling itself lives in the policy table
# (``orchestration/policy.yaml`` → ``completion_budget``) per output profile (ADR-0015).
# This is only the floor below which an estimate is never clamped.
FORMATTER_MIN_COMPLETION_TOKENS = 1_024

# Soft composition bias for the model (prompt playbook) — closed set (010/055).
# plain_text / content_generation / document_generation preserve the source's own
# shape: compiling a joke or a drafted letter into icon sections changes its meaning.
# social_reply: synthesize a short phatic reply — user_text is stimulus, not source prose.
# ``FormatterStyleHint`` lives in ``domain/policies/types.py`` (one source) and is
# re-exported here for agent-package imports (010).
