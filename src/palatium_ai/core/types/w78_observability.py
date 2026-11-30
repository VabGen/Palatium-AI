# src/palatium_ai/core/types/w78_observability.py

"""Closed label sets for W7–W8 cost / retry / schema / cap metrics (040, ADR-0011)."""

from __future__ import annotations

from typing import Final, Literal, get_args

#: ``palatium_llm_tokens_total{direction}`` — input = prompt, output = completion.
LLMTokenDirection = Literal["input", "output"]

#: Outcome of a single retry decision (LLM or tool).
RetryOutcome = Literal["retried", "exhausted", "not_retryable", "verify_skip"]

#: D9-2: why a turn ended with the degraded Intent. Closed on purpose — the label is read
#: by the 2 %-share rule (MASTER_PLAN §3.2.7 п.4), so a typo must not split the series.
#: ``latency_guard`` is not a classifier failure: it says *the retry* was refused because
#: the projected turn would overshoot the narrowest row (§3.2.6 п.3).
IntentDegradedReason = Literal["invalid_json", "transient", "timeout", "refusal", "latency_guard", "circuit_open"]

#: D9-2: why the Intent retry gate is closed. ``missing`` — no ``intent_retry`` block at
#: all; ``expired`` — ``measured_at + max_age_days < today``; ``model_changed`` — the model
#: is unset or differs from ``tier_small_model`` (§3.2.7 п.2).
IntentRetryGateReason = Literal["missing", "expired", "model_changed"]

#: D9-2: which label the classifier failed to produce. The substituted raw text never
#: becomes a label (040/020): only "the key was absent" vs "the value was unknown".
IntentLabelDefaultedKind = Literal["absent", "unknown"]

#: Why harness schema gate rejected an agent output (before agent.verify / LLM-judge).
SchemaMismatchReason = Literal["type_mismatch", "missing_output", "unregistered_role"]

#: Which concurrency ceiling was hit.
SubagentCapKind = Literal["max_parallel", "max_total"]

LLM_TOKEN_DIRECTIONS: Final[frozenset[str]] = frozenset(get_args(LLMTokenDirection))
RETRY_OUTCOMES: Final[frozenset[str]] = frozenset(get_args(RetryOutcome))
SCHEMA_MISMATCH_REASONS: Final[frozenset[str]] = frozenset(get_args(SchemaMismatchReason))
SUBAGENT_CAP_KINDS: Final[frozenset[str]] = frozenset(get_args(SubagentCapKind))
INTENT_DEGRADED_REASONS: Final[frozenset[str]] = frozenset(get_args(IntentDegradedReason))
INTENT_RETRY_GATE_REASONS: Final[frozenset[str]] = frozenset(get_args(IntentRetryGateReason))
INTENT_LABEL_DEFAULTED_KINDS: Final[frozenset[str]] = frozenset(get_args(IntentLabelDefaultedKind))


def coerce_llm_token_direction(direction: str | None) -> LLMTokenDirection:
    value = (direction or "").strip().lower()
    if value in {"input", "prompt"}:
        return "input"
    if value in {"output", "completion"}:
        return "output"
    return "input"


__all__ = [
    "INTENT_DEGRADED_REASONS",
    "INTENT_LABEL_DEFAULTED_KINDS",
    "INTENT_RETRY_GATE_REASONS",
    "LLM_TOKEN_DIRECTIONS",
    "RETRY_OUTCOMES",
    "SCHEMA_MISMATCH_REASONS",
    "SUBAGENT_CAP_KINDS",
    "IntentDegradedReason",
    "IntentLabelDefaultedKind",
    "IntentRetryGateReason",
    "LLMTokenDirection",
    "RetryOutcome",
    "SchemaMismatchReason",
    "SubagentCapKind",
    "coerce_llm_token_direction",
]
