# src/palatium_ai/core/observability/metrics.py

"""Prometheus metrics registry (040) — palatium_* names only."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from threading import Lock
from typing import TYPE_CHECKING, Final, Literal

from palatium_ai.core.observability.error_report import error_codes
from palatium_ai.core.types.w78_observability import (
    INTENT_DEGRADED_REASONS as _INTENT_DEGRADED_REASONS,
    INTENT_LABEL_DEFAULTED_KINDS as _INTENT_LABEL_DEFAULTED_KINDS,
    INTENT_RETRY_GATE_REASONS as _INTENT_RETRY_GATE_REASONS,
    RETRY_OUTCOMES as _RETRY_OUTCOMES,
    IntentDegradedReason,
    IntentLabelDefaultedKind,
    IntentRetryGateReason,
    RetryOutcome,
)

if TYPE_CHECKING:
    from palatium_ai.domain.policies.types import (
        FormatterGenerationPath,
        FormatterSchemaOutcome,
        LocaleRepairOutcome,
        PartialBlockOutcome,
    )

# Adaptive Grounding latency histogram — custom buckets (pre-flip hardening).
GROUNDING_LATENCY_BUCKETS: Final[tuple[float, ...]] = (
    0.1,
    0.25,
    0.5,
    1.0,
    2.0,
    5.0,
    10.0,
    20.0,
    40.0,
    60.0,
)

#: Closed outcome set of ``palatium_memory_notes_block_total`` (D4b-3). Free-form labels
#: would split the denominator silently: Prometheus never merges two spellings of one
#: outcome, so a typo would look like a dropped series rather than a bug.
_NOTES_BLOCK_OUTCOMES: Final[frozenset[str]] = frozenset({"delivered", "delivered_partial", "dropped_marker", "dropped_blank"})

#: Closed outcome set of ``palatium_motive_attribution_total`` (C6): a fabricated
#: motive sentence is either dropped with the rest of the answer kept, or it took the
#: whole block with it. Anything else is a bug in the caller, not a new series.
_MOTIVE_ATTRIBUTION_OUTCOMES: Final[frozenset[str]] = frozenset({"stripped", "emptied"})

#: Closed ``CompletionOutcome`` set (domain/llm/models.py) — harness completion stop axis.
_LLM_COMPLETION_OUTCOMES: Final[frozenset[str]] = frozenset({"complete", "incomplete", "refusal"})

#: Closed ``ActionKind`` set (S-03): a dropped tag is labelled by the kind the model
#: asked for, so the only extra series is ``unknown`` for a caller passing garbage.
_HITL_ACTION_KINDS: Final[frozenset[str]] = frozenset({"approve", "reject", "confirm", "dismiss", "custom", "format"})

#: Human resolve of an HITL card (H1 / ADR 0028 stage 4): outcome is approve|deny|dismiss|other —
#: never free text, never card/tool/user ids (040).
_HITL_DECISION_OUTCOMES: Final[frozenset[str]] = frozenset({"approve", "deny", "dismiss", "other"})
#: ``HITLCardPurpose`` closed set + ``unknown`` for a caller passing garbage.
_HITL_DECISION_PURPOSES: Final[frozenset[str]] = frozenset({"quality_review", "mcp_tool_approval", "user_choice", "unknown"})

#: Closed reasons of ``palatium_memory_extract_fact_dropped_total`` (S-06).
_MEMORY_FACT_DROP_REASONS: Final[frozenset[str]] = frozenset({"quote_not_in_user_turn", "sensitive_pii", "scope_not_allowed"})

#: Closed source set of ``palatium_memory_rewrite_hints_dropped_total``. ``MemoryHit.source``
#: is typed ``str`` for wire compatibility, so a caller could pass anything; only these
#: three select tiers exist today and everything else folds into ``other`` (040).
_MEMORY_HINT_SOURCES: Final[frozenset[str]] = frozenset({"scratchpad", "medium", "graph"})

#: Closed reason set of ``palatium_memory_graph_redacted_total``: the three paths that may
#: erase graph text. A free-form label would let a typo mint a new series, and a label with
#: user data in it would leak it to the scrape endpoint.
_MEMORY_GRAPH_REDACT_REASONS: Final[frozenset[str]] = frozenset({"forget", "clear", "retention"})

#: Closed stage set of ``palatium_memory_embedding_failed_total``. Only the write path
#: degrades today (a failed embed stores ``embedding = NULL`` and retrieval falls back to
#: FTS); a deferred ``embed_entry`` or a query-stage counter is a deliberate edit here, so
#: a typo at a call site cannot mint a series no alert reads.
_MEMORY_EMBED_FAIL_STAGES: Final[frozenset[str]] = frozenset({"put"})

#: Closed ``error_type`` set of the same counter: reuses the ``ErrorCode`` vocabulary
#: (``core/observability/error_report.py``), which is derived from the exception *type*
#: and never from its message — a provider message can carry a key or a user quote, and a
#: scrape endpoint is a durable sink.
_MEMORY_EMBED_FAIL_TYPES: Final[frozenset[str]] = frozenset(error_codes())

#: Closed reason set of ``palatium_memory_graph_fallback_total``: why a ``neo4j`` backend
#: ended up serving from the in-memory stub. Each value is a *different* operator action
#: (set a password / install the driver / fix the URI / accept that retention has no graph),
#: so folding them into one label would hide which fix is needed.
_MEMORY_GRAPH_FALLBACK_REASONS: Final[frozenset[str]] = frozenset(
    {"missing_password", "import_error", "invalid_config", "retention_no_transport"}
)

#: Closed backend vocabulary for ``palatium_memory_graph_backend{configured,effective}``.
#: ``configured`` is the setting, ``effective`` is what was actually built — the pair is the
#: only way to tell "in_memory because that is the config" from "in_memory because we degraded".
_MEMORY_GRAPH_BACKENDS: Final[frozenset[str]] = frozenset({"neo4j", "in_memory"})

#: Closed outcome set of ``palatium_i18n_message_total`` (ADR 0020, Slice 3): the line was
#: found in the locale's own catalog (``resolved``), in the script family's catalog
#: (``fallback``), in none of them although the locale is known (``missing`` — a deleted
#: key or a data-driven code), or the locale could not be mapped to a language at all
#: (``unresolved`` — no ground to pick any language, so the line is dropped).
_I18N_OUTCOMES: Final[frozenset[str]] = frozenset({"resolved", "fallback", "missing", "unresolved"})

#: Declared catalog languages (``src/palatium_ai/locales``). Any other resolved subtag is
#: folded into ``other`` so a user-supplied tag cannot create an unbounded label set.
_I18N_LANGS: Final[frozenset[str]] = frozenset({"ru", "en", "uk", "be", "kk", "de", "fr", "es", "zh", "ar", "he"})

#: Trust-notice axes (ADR 0022/0023). ``kind`` is which guarantee rendered; ``outcome`` is
#: how the catalog answered. Closed because a typo would silently split the series and the
#: alert ``no_catalog_copy > 0`` would stop firing on the exact locale that broke.
_TRUST_NOTICE_KINDS: Final[frozenset[str]] = frozenset({"provenance", "assumption"})
_TRUST_NOTICE_OUTCOMES: Final[frozenset[str]] = frozenset({"rendered", "no_catalog_copy", "basis_unknown"})
#: Locale label set for ``palatium_trust_notice_total``; ``other`` absorbs everything else
#: (including ``und`` and unmappable tags), so the label cannot grow with user input.
_TRUST_NOTICE_LOCALES: Final[frozenset[str]] = _I18N_LANGS | {"other"}

#: Closed production paths for ``palatium_answer_path_total`` (alive). Unknown collapses
#: to ``other`` so a typo cannot invent a time series (040).
_ANSWER_PATHS: Final[frozenset[str]] = frozenset(
    {
        "identity_reply",
        "profile_slot_answer",
        "profile_name_hypothesis",
        "memory_mutation",
        "memory_overview_empty",
        "clarification",
        "grounded_render",
        "worker_writer",
        "formatter_fast_path",
        "formatter_llm",
        "budget_exhausted",
        "other",
    }
)

#: Share of identity-class asks that took the narrow slot card vs living path.
_IDENTITY_ROUTES: Final[frozenset[str]] = frozenset(
    {
        "slot_lookup",
        "living_overview",
        "living_low_confidence",
    }
)

#: Expand quality outcomes (alive): first-pass ok, one repair succeeded, or
#: extractive degraded quotes when repair still fails / budget blocks retry.
_EXPAND_OUTCOMES: Final[frozenset[str]] = frozenset({"ok", "repaired", "extractive", "degraded"})


def _locale_label(locale: str) -> str:
    """Fold a user-supplied locale into a closed label set (11 shipped languages + ``other``).

    One normaliser for every counter whose only open axis is the locale: the tag reaches
    us from the client, so without the fold a single request could mint a new Prometheus
    series (040). Both ``-`` and ``_`` separate subtags — Java/HTTP clients send ``ru_RU``,
    and splitting on ``-`` alone silently folded a known language into ``other``, hiding
    which catalogue a turn actually needed.
    """
    language = locale.replace("_", "-").split("-", 1)[0].strip().lower()
    return language if language in _TRUST_NOTICE_LOCALES else "other"


#: Public types for the one call site (``formatter/notices.py``): the renderer cannot pass
#: a label outside the closed set without a type error.
TrustNoticeKind = Literal["provenance", "assumption"]
TrustNoticeOutcome = Literal["rendered", "no_catalog_copy", "basis_unknown"]


class _NoopMetric:
    """No-op Prometheus metric implementation (dev/test fallback)."""

    def labels(self, *_args: object, **_kwargs: object) -> _NoopMetric:
        return self

    def inc(self, *_args: object, **_kwargs: object) -> None:
        return None

    def observe(self, *_args: object, **_kwargs: object) -> None:
        return None

    def set(self, *_args: object, **_kwargs: object) -> None:
        return None


try:  # pragma: no cover - optional dependency
    from prometheus_client import (
        Counter as _PromCounter,
        Gauge as _PromGauge,
        Histogram as _PromHistogram,
    )

    _palatium_agent_request_duration_seconds: _PromHistogram | _NoopMetric = _PromHistogram(
        "palatium_agent_request_duration_seconds",
        "Agent node execution duration (seconds).",
        ["agent_type", "node_name"],
    )
    _palatium_agent_errors_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_agent_errors_total",
        "Agent errors total.",
        ["agent_type", "error_type"],
    )
    _palatium_agent_human_escalation_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_agent_human_escalation_total",
        "Human escalation total.",
        ["reason"],
    )
    _palatium_hitl_deny_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_hitl_deny_total",
        "HITL deny-path total (forge, conflict, expired, forbidden, …).",
        ["reason"],
    )
    _palatium_hitl_decision_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_hitl_decision_total",
        "Human HITL card resolutions by closed outcome and purpose (no ids/text).",
        ["outcome", "purpose"],
    )
    _palatium_hitl_card_replay_rejected_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_hitl_card_replay_rejected_total",
        "HITL card replay rejected total.",
    )
    _palatium_turn_hop_budget_exceeded_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_turn_hop_budget_exceeded_total",
        "Turns exceeding configured hop latency budget.",
    )
    # SPEC-007: one series per axis, split by mode so a shadow rollout is measurable
    # without being mistaken for a turn that was actually stopped.
    _palatium_turn_budget_exhausted_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_turn_budget_exhausted_total",
        "Model requests refused (or, in shadow, would have been refused) by the turn budget guard.",
        ["axis", "mode"],
    )
    _palatium_agent_token_usage_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_agent_token_usage_total",
        "LLM token usage total.",
        ["model", "agent_type", "direction", "agent_name"],
    )
    _palatium_agent_cost_usd_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_agent_cost_usd_total",
        "Estimated LLM cost in USD.",
        ["model", "direction"],
    )
    # W7.2 first-class cost surface (dual-write alongside legacy agent_* series).
    # ``agent`` keeps the *role* (existing dashboards aggregate by it); ``agent_name`` is
    # the concrete agent, because a role is not an agent: two context-enricher agents and
    # ``attachment_map`` (role ``researcher``) would otherwise share one cost bucket (P2).
    _palatium_llm_tokens_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_llm_tokens_total",
        "LLM tokens by agent/model/direction (input|output).",
        ["agent", "model", "direction", "agent_name"],
    )
    _palatium_llm_cost_usd_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_llm_cost_usd_total",
        "Estimated LLM cost in USD by agent/model.",
        ["agent", "model", "agent_name"],
    )
    _palatium_subagent_cap_hits_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_subagent_cap_hits_total",
        "Subagent concurrency cap hits (max_parallel|max_total).",
        ["cap"],
    )
    _palatium_subagent_context_ratio: _PromHistogram | _NoopMetric = _PromHistogram(
        "palatium_subagent_context_ratio",
        "Child AgentInput size / parent context size (W7.1 freshness).",
        ["parent_role", "child_role"],
        buckets=(0.05, 0.1, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 4.0),
    )
    _palatium_llm_cost_missing_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_llm_cost_missing_total",
        "LLM completions with tokens but no resolvable USD cost (gateway absent).",
        ["reason"],
    )
    _palatium_llm_fallback_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_llm_fallback_total",
        "LLM calls that failed over from primary to another provider in the chain.",
        ["to_provider"],
    )
    _palatium_llm_completion_outcome_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_llm_completion_outcome_total",
        "LLM completions by closed finish-reason class (complete|incomplete|refusal).",
        ["outcome"],
    )
    _palatium_llm_call_inflight: _PromGauge | _NoopMetric = _PromGauge(
        "palatium_llm_call_inflight",
        "Concurrent LLM calls held by the Harness semaphore (in_flight|waiting).",
        ["state"],
    )
    _palatium_llm_call_limit: _PromGauge | _NoopMetric = _PromGauge(
        "palatium_llm_call_limit",
        "Configured max concurrent LLM calls (budgets.max_concurrent_llm_calls).",
    )
    _palatium_rbac_denied_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_rbac_denied_total",
        "RBAC tool denials total.",
        ["agent_type", "tool_name"],
    )
    _palatium_tool_calls_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_tool_calls_total",
        "ToolExecutor invocations after RBAC (success/error/denied).",
        ["agent_type", "tool_name", "outcome"],
    )
    _palatium_tool_call_duration_seconds: _PromHistogram | _NoopMetric = _PromHistogram(
        "palatium_tool_call_duration_seconds",
        "ToolExecutor handler duration in seconds (RBAC-allowed calls only).",
        ["agent_type", "tool_name", "outcome"],
    )
    _palatium_agent_handoffs_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_agent_handoffs_total",
        "LangGraph conditional edge handoffs (coordinator routing).",
        ["from_node", "to_node", "reason"],
    )
    _palatium_worker_execution_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_worker_execution_total",
        "Worker execution slot outcomes by origin kind.",
        ["worker_kind", "status"],
    )
    # I1: a non-zero ``missing`` rate is a defect, not a tuning knob — the worker reported
    # success while citing nothing from the attachment it was given (000 I1, docs/slo.md SLO-B1).
    _palatium_worker_evidence_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_worker_evidence_total",
        "Worker success by measured evidence: verbatim-backed answer vs nothing cited.",
        ["worker_kind", "outcome"],
    )
    _palatium_circuit_breaker_state: _PromGauge | _NoopMetric = _PromGauge(
        "palatium_circuit_breaker_state",
        "Circuit breaker state (0=closed, 1=half_open, 2=open).",
        ["target"],
    )
    _palatium_memory_query_duration_seconds: _PromHistogram | _NoopMetric = _PromHistogram(
        "palatium_memory_query_duration_seconds",
        "Memory query duration (seconds).",
    )
    _palatium_memory_entry_size_bytes: _PromHistogram | _NoopMetric = _PromHistogram(
        "palatium_memory_entry_size_bytes",
        "Memory entry size in bytes.",
        ["memory_type"],
    )
    # The write path must not depend on a reachable embedding provider: a failed embed
    # stores the row with ``embedding = NULL`` and retrieval falls back to FTS, so the
    # turn still answers. Silent by construction — this series is the only signal that
    # recall quality dropped (``stage`` closed; ``error_type`` from the closed ErrorCode set).
    _palatium_memory_embedding_failed_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_memory_embedding_failed_total",
        "Optional embedding failed; the row/query degraded to full-text only.",
        ["stage", "error_type"],
    )
    _palatium_memory_extract_queue_depth: _PromGauge | _NoopMetric = _PromGauge(
        "palatium_memory_extract_queue_depth",
        "Pending+running durable extract jobs.",
    )
    _palatium_memory_extract_queue_lag_seconds: _PromGauge | _NoopMetric = _PromGauge(
        "palatium_memory_extract_queue_lag_seconds",
        "Age of oldest pending extract job (seconds).",
    )
    _palatium_memory_extract_dead_letter_total: _PromGauge | _NoopMetric = _PromGauge(
        "palatium_memory_extract_dead_letter_total",
        "Extract jobs in dead-letter status.",
    )
    _palatium_memory_extract_enqueue_refused_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_memory_extract_enqueue_refused_total",
        "Extract enqueues refused by a capacity ceiling (M3 E7).",
        ["reason"],
    )
    _palatium_memory_recall_at_k: _PromGauge | _NoopMetric = _PromGauge(
        "palatium_memory_recall_at_k",
        "Offline eval Recall@k (Pushgateway / nightly); not runtime hit-rate (040 / M7).",
        ["k"],
    )
    # Not a failure: the policy decided this turn has nothing recallable (060/080).
    # Separate from *_enqueue_refused_total, which means "wanted to, capacity said no".
    _palatium_memory_extract_skipped_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_memory_extract_skipped_total",
        "Extract jobs not enqueued because the turn carries nothing recallable.",
        ["reason"],
    )
    # S-06: a candidate the extractor proposed and the server refused. ``reason`` is a
    # closed set (quote/PII/scope); a non-zero series means poisoning or over-reach, not
    # bad luck, so it is read next to ``memory_extract_fact`` counts (040).
    _palatium_memory_extract_fact_dropped_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_memory_extract_fact_dropped_total",
        "Extract candidates dropped by the evidence/PII/scope gate, by reason.",
        ["reason"],
    )
    _palatium_memory_promote_errors_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_memory_promote_errors_total",
        "Medium→graph promote batch failures.",
        ["error_type"],
    )
    # A blocked PII supersede is *not* an error: the batch did the right thing. It is a
    # durable human decision nobody has requested yet (M5 audit F3), so it needs its own
    # series — counting it as an error would keep the error alert firing forever.
    _palatium_memory_promote_blocked_pii_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_memory_promote_blocked_pii_total",
        "Promote candidates held back because a PII fact would be silently flipped.",
    )
    _palatium_memory_recall_source_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_memory_recall_source_total",
        "Hot-path memory Select outcomes by source (Super Brain SB0).",
        ["source"],
    )
    # D4b-3: the notes channel is the one prompt block whose loss is silent. A pin that quotes
    # a protocol fence is withheld by the I4 guard, and before this series nothing anywhere
    # said so — the answer just missed an instruction the user gave.
    _palatium_memory_notes_block_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_memory_notes_block_total",
        "RECENT NOTES prompt channel: delivered vs withheld by the I4 marker guard.",
        ["outcome"],
    )
    # CMD0/ADR 0008: origin ceiling + staged trust (labels closed; no user_id).
    _palatium_memory_trust_upgrade_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_memory_trust_upgrade_total",
        "Medium trust upgrades inferred→verified (corroboration / HITL verify).",
        ["reason"],
    )
    _palatium_memory_origin_ceiling_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_memory_origin_ceiling_total",
        "Origin-ceiling actions on Select/promote (demoted|excluded|promote_blocked).",
        ["action"],
    )
    # CMD2: prompt-cache tier hints + provider-reported cache token accounting.
    _palatium_prompt_cache_hint_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_prompt_cache_hint_total",
        "Prompt assembly cache-control hints by tier (CMD2).",
        ["tier"],
    )
    _palatium_prompt_cache_tokens_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_prompt_cache_tokens_total",
        "Provider prompt-cache tokens (read=hit, write=miss/create).",
        ["direction"],
    )
    _palatium_attachment_sticky_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_attachment_sticky_total",
        "Sticky attachment resolve actions (explicit/skip/rehydrate/clear).",
        ["action"],
    )
    _palatium_context_tokens_used: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_context_tokens_used",
        "Context tokens delivered to agents.",
        ["agent_type"],
    )
    _palatium_audit_write_failures_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_audit_write_failures_total",
        "Audit chain write failures (degraded path).",
    )
    _palatium_secret_redactions_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_secret_redactions_total",
        "Secret-shaped values masked instead of forwarded (020).",
        ["agent_type", "stage"],
    )
    _palatium_pii_detected_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_pii_detected_total",
        "PII spans detected by kind and boundary profile (020).",
        ["kind", "profile"],
    )
    _palatium_constitution_violation_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_constitution_violation_total",
        "Answer-constitution violations by article and origin (deterministic|judge).",
        ["principle", "source"],
    )
    _palatium_attachment_parse_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_attachment_parse_total",
        "Attachment parse outcomes by extraction source (closed label sets).",
        ["extraction_source", "media_kind"],
    )
    _palatium_attachment_read_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_attachment_read_total",
        "On-demand attachment reads (platform.read_attachment).",
        ["kind", "ocr_applied", "ocr_engine", "ocr_cached"],
    )
    # Semantic input screen (P3): a flagged document is still admitted as fenced
    # data, so this counter is the only aggregate view of how often the model layer
    # disagrees with the regex gate. Closed labels: outcome x category.
    _palatium_input_screen_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_input_screen_total",
        "Semantic input-screen verdicts on extracted attachment text (P3).",
        ["outcome", "category"],
    )
    # Every image that could have been sent to a vision model: allowed or refused with
    # a typed reason. A silent drop would look like "the model ignored my picture" (040).
    _palatium_vision_image_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_vision_image_total",
        "Chat image parts by admission outcome (closed label sets, ADR 0007).",
        ["outcome", "reason"],
    )
    # Any non-zero rate means bytes were silently replaced with U+FFFD on a decode
    # fallback; the extracted text may differ from the file. Watch, not a knob (040).
    _palatium_utf8_decode_failures_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_utf8_decode_failures_total",
        "Text decodes that fell back to errors=replace (lossy).",
        ["kind"],
    )
    # ADR 0029: closed outcome enum only — never label with user_id / code / stdout.
    _palatium_code_execute_outcome_total: _PromCounter | _NoopMetric = _PromCounter(
        "code_execute_outcome_total",
        "Python sandbox job outcomes (ADR 0029).",
        ["outcome"],
    )
    _palatium_code_execute_duration_seconds: _PromHistogram | _NoopMetric = _PromHistogram(
        "code_execute_duration_seconds",
        "Python sandbox wall time (seconds).",
    )
    _palatium_turn_duration_seconds: _PromHistogram | _NoopMetric = _PromHistogram(
        "palatium_turn_duration_seconds",
        "End-to-end intent process turn duration (seconds).",
        ["task_kind", "strategy"],
    )
    _palatium_llm_ttft_seconds: _PromHistogram | _NoopMetric = _PromHistogram(
        "palatium_llm_ttft_seconds",
        "Time to first LLM stream token (seconds).",
    )
    _palatium_sse_ttft_seconds: _PromHistogram | _NoopMetric = _PromHistogram(
        "palatium_sse_ttft_seconds",
        "Time to first user-visible answer_delta on the SSE turn (seconds).",
    )
    # Structured preview: submit → first ``block_delta``. Separate from TTFT because
    # the typed preview can start later than prose (the first element must close) and
    # a regression here is invisible in ``palatium_sse_ttft_seconds`` (040).
    _palatium_sse_first_block_seconds: _PromHistogram | _NoopMetric = _PromHistogram(
        "palatium_sse_first_block_seconds",
        "Time to first typed block_delta on the SSE turn (seconds).",
    )
    # Any non-zero rate is a bug, not a tuning knob: it means a frame we already
    # painted was overwritten (layout shift). Alert on increase(...) > 0 (040).
    _palatium_sse_layout_shift_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_sse_layout_shift_total",
        "SSE replace/replace-pending frames that overwrite already-shown content.",
        ["contract"],
    )
    # The answer the client ends up with is not the answer it watched stream: the
    # social-turn "streamed one answer, then a template" defect (live 2026-11-30).
    # Layout shift counts a repaint frame; this counts a final body that never matched
    # what was painted — a different failure mode, so a different series (040).
    _palatium_sse_answer_mismatch_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_sse_answer_mismatch_total",
        "Turns whose final answer text was not what the SSE preview painted.",
        ["surface"],
    )
    # Kill-switch ``writer_tier_from_policy`` flipped while gateway small≡mid upstream
    # (ADR 0028 / B): selective mid is a no-op — alert, do not pretend quality rose.
    _palatium_writer_tier_noop_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_writer_tier_noop_total",
        "writer_tier_from_policy enabled while tier-small and tier-mid share upstream.",
        ["reason"],
    )
    _palatium_cache_hit_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_cache_hit_total",
        "Application cache hits by layer.",
        ["cache_layer"],
    )
    _palatium_cache_miss_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_cache_miss_total",
        "Application cache misses by layer.",
        ["cache_layer"],
    )
    _palatium_grounding_mode_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_grounding_mode_total",
        "Turns classified by Adaptive Grounding mode.",
        ["mode"],
    )
    _palatium_grounding_degraded_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_grounding_degraded_total",
        "Empty retrieval degraded to parametric LLM (optional grounding).",
        ["mode"],
    )
    _palatium_grounding_required_empty_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_grounding_required_empty_total",
        "Required grounding with empty retrieval (clarification path).",
    )
    _palatium_grounding_satisfied_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_grounding_satisfied_total",
        "Retrieval satisfied Adaptive Grounding (sources present).",
        ["mode"],
    )
    _palatium_grounding_flag_off_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_grounding_flag_off_total",
        "Empty retrieval took Adaptive Grounding OFF stub path.",
    )
    _palatium_grounding_latency_seconds: _PromHistogram | _NoopMetric = _PromHistogram(
        "palatium_grounding_latency_seconds",
        "Adaptive Grounding empty-path handling latency (degrade or clarify).",
        ["mode", "degraded"],
        buckets=GROUNDING_LATENCY_BUCKETS,
    )
    _palatium_grounding_rollout_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_grounding_rollout_total",
        "Hits per Adaptive Grounding sticky-rollout decision.",
        ["enabled"],
    )
    _palatium_grounding_hallucination_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_grounding_hallucination_total",
        "Sampled hallucination detections on degraded responses.",
    )
    _palatium_grounding_judge_runs_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_grounding_judge_runs_total",
        "LLM-judge invocations for grounding (sampled).",
    )
    _palatium_grounding_judge_failed_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_grounding_judge_failed_total",
        "Grounding LLM-judge failures (fire-and-forget; quality signal unreliable).",
    )
    # Decomposed judge (W4): one histogram with a dimension label rather than four
    # metrics — the axes are values of one measurement, not four different facts (040).
    _palatium_judge_score: _PromHistogram | _NoopMetric = _PromHistogram(
        "palatium_judge_score",
        "LLM-judge score per decomposed dimension (W4).",
        ["dimension"],
    )
    # A failed call leaves an axis unmeasured; the verdict must then say "review",
    # never "pass" — so failures are counted instead of logged away.
    _palatium_judge_failed_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_judge_failed_total",
        "Decomposed judge calls that produced no score, by dimension.",
        ["dimension"],
    )
    _palatium_grounding_clarification_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_grounding_clarification_total",
        "Clarification responses emitted (hash8 + length bucket; never raw query).",
        ["query_hash", "len_bucket"],
    )
    # Accepted-outcome observability: an empty scope is not a failure (see docs/slo.md),
    # so its frequency needs a counter of its own, split by the decision it took.
    _palatium_grounding_empty_corpus_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_grounding_empty_corpus_total",
        "Empty retrieval over a scope with no documents (observation; not an error).",
        ["grounding", "outcome"],
    )
    # ADR 0008 trust is monotone in the safe direction: a plain re-save must not demote
    # a human-confirmed fact. Counted instead of raised, so the write still lands.
    _palatium_memory_trust_downgrade_blocked_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_memory_trust_downgrade_blocked_total",
        "Writes that tried to demote a verified memory row; verified was kept.",
    )
    # Recall hygiene: a hit that exists but may not shape the rewritten ask. Split by the
    # closed source set so the graph share is measurable against
    # ``palatium_memory_recall_source_total{source="graph"}`` (plan §16 provenance).
    _palatium_memory_rewrite_hints_dropped_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_memory_rewrite_hints_dropped_total",
        "Budgeted memory hints withheld from query rewriting (closed source set).",
        ["source"],
    )
    # The 365-day ceiling is a silent-looking event: the write succeeds and only the
    # trust axis changes. Counted so a fact that can no longer rewrite the ask is visible.
    _palatium_memory_verified_ceiling_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_memory_verified_ceiling_total",
        "Verified writes past the absolute ceiling; the fact was demoted to inferred.",
    )
    # Not a gate and not a runtime metric: a nightly report counts the facts whose
    # verification period ends inside the lead window, so the owner can size the
    # re-confirmation UX before it exists (memory-max-pro §16).
    _palatium_memory_verified_reconfirm_due: _PromGauge | _NoopMetric = _PromGauge(
        "palatium_memory_verified_reconfirm_due",
        "Verified facts whose verification period ends within the lead window (report job).",
    )
    # A cross-tenant count below the k-anonymity floor is withheld, never published: the
    # gauge stays at 0 and this flag says why, so an alert on `due > 0` cannot fire on a
    # number the database refused to reveal.
    _palatium_memory_verified_reconfirm_suppressed: _PromGauge | _NoopMetric = _PromGauge(
        "palatium_memory_verified_reconfirm_suppressed",
        "1 when the re-confirmation count was withheld by the k-anonymity floor (report job).",
    )
    # P1-1 follow-up: "Clear my memories" resolves thread buckets through ``sessions``. The
    # gauge is the size of one approved clear (how much personal data it had to walk), and
    # the counter is the case that used to be silent — the user owns more threads than one
    # page, so the clear erased the first ``MAX_CLEAR_THREADS`` and said so.
    _palatium_memory_clear_threads: _PromGauge | _NoopMetric = _PromGauge(
        "palatium_memory_clear_threads",
        "Thread buckets one approved Clear walked (last observed; capped at MAX_CLEAR_THREADS).",
    )
    _palatium_memory_clear_thread_cap_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_memory_clear_thread_cap_total",
        "Approved clears that hit the thread cap: only the first page of buckets was erased.",
    )
    # Measurement, not deletion: rows owned by ``thread:<id>`` with no ``sessions`` row are
    # unreachable by owner-scoped reads and can only be reclaimed by retention. Before this
    # series nobody knew whether such rows exist or how many, so "clear left a residue" was
    # an opinion. A gauge: rows leave the set when retention deletes them.
    _palatium_memory_residual_thread_rows: _PromGauge | _NoopMetric = _PromGauge(
        "palatium_memory_residual_thread_rows",
        "memory.entries rows owned by a thread that has no sessions row (report job).",
    )
    # Graph erasure is a different store, so it needs its own series: "the clear ran" and
    # "the graph text is gone" were previously the same statement, and that is exactly the
    # gap the audit named. ``reason`` is a closed set (forget / clear / retention).
    _palatium_memory_graph_redacted_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_memory_graph_redacted_total",
        "MemoryFact nodes whose text was replaced by the redaction marker (closed reason set).",
        ["reason"],
    )
    _palatium_memory_graph_retention_deleted_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_memory_graph_retention_deleted_total",
        "MemoryFact nodes deleted by the neo4j_memory_fact retention class after grace.",
    )
    # A degraded graph is invisible to the user: recall silently loses the long-term tier
    # and answers still look fine, so `GRAPH_QUERY_BACKEND=neo4j` with no password used to
    # be a warning line at boot and nothing else. The counter says a build *degraded*; the
    # gauge pair below distinguishes it from `in_memory` chosen on purpose.
    _palatium_memory_graph_fallback_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_memory_graph_fallback_total",
        "Graph ports built in-memory although a real backend was requested (closed reason set).",
        ["reason"],
    )
    _palatium_memory_graph_backend: _PromGauge | _NoopMetric = _PromGauge(
        "palatium_memory_graph_backend",
        "1 for the built graph backend pair: configured (setting) vs effective (what was built).",
        ["configured", "effective"],
    )
    _palatium_transform_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_transform_total",
        "Requested prior-content transformation kind (closed label set).",
        ["kind"],
    )
    _palatium_response_shape_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_response_shape_total",
        "Requested answer-body shape and its compliance outcome (closed label sets).",
        ["shape", "outcome"],
    )
    # Deterministic lint is the only signal for defects that are valid per schema but
    # wrong for the user (repeated prose, dangling [n], markdown residue). Both labels
    # are closed sets owned by ``domain/content/lint``; the counter never blocks a turn.
    _palatium_content_lint_findings_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_content_lint_findings_total",
        "Deterministic ContentDocument lint findings by rule and severity.",
        ["rule", "severity"],
    )
    _palatium_motive_attribution_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_motive_attribution_total",
        "Fabricated self-attributed motive sentences removed at the formatter boundary (closed outcome set).",
        ["outcome"],
    )
    # Schema validity, content lint and judge score answer three different questions
    # (prompt/model vs business rules vs meaning) and must never be averaged together.
    # This counter owns the first one; ``unsupported`` stays out of its ratio (040).
    _palatium_formatter_schema_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_formatter_schema_total",
        "Formatter generation attempts by contract and schema verdict.",
        ["path", "outcome"],
    )
    # Structured preview health: a closed streamed block that never became a
    # ``block_delta``. ``invalid`` means the model broke the ContentBlock contract
    # mid-stream; ``unparsable`` means the scanner saw a closed element that is not
    # JSON (protocol defect). Both are invisible in the final-document ratio until
    # the whole document fails, so they need their own series (040).
    _palatium_formatter_partial_block_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_formatter_partial_block_total",
        "Streamed ContentDocument blocks that never became a typed frame.",
        ["outcome"],
    )
    # How the cosmetic locale repair ended (F1/F2). Its own counter, not a
    # ``node_execution`` observation: that metric is a latency histogram, and a repair
    # outcome is not a duration — reusing it would put zero-second samples into
    # ``palatium_agent_request_duration_seconds`` for a name that never ran as a node.
    # ``repaired`` means the answer actually changed language; a repair that ran and did
    # not reach the requested locale is ``failed_kept_document`` (the turn kept the last
    # valid document), ``skipped_budget`` is the hop-budget gate, and
    # ``skipped_unsupported_block`` is a document whose GFM projection loses a block type
    # (chart/widget) — a cosmetic rewrite must not downgrade it.
    _palatium_formatter_locale_repair_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_formatter_locale_repair_total",
        "Locale repair passes by outcome (repaired / failed_kept_document / skipped_budget / skipped_unsupported_block).",
        ["outcome"],
    )
    # Fraction of HeadingBlock slots with an IconToken after PresentationIconPolicy
    # enrich (kimi-answer-formatting F5). Observed per finished document; 1.0 is dense.
    _palatium_formatter_icon_coverage: _PromHistogram | _NoopMetric = _PromHistogram(
        "palatium_formatter_icon_coverage",
        "Share of headings carrying an icon after enrich (0..1).",
        buckets=(0.0, 0.25, 0.5, 0.75, 1.0),
    )
    # C23: the retry budgets nest (parse attempts × repairs × harness retries), so "how
    # many LLM calls did one Formatter turn cost?" has to be measured, not inferred from
    # logs. Buckets stop at 8 because >8 is already a defect, not a distribution tail.
    _palatium_formatter_turn_llm_calls: _PromHistogram | _NoopMetric = _PromHistogram(
        "palatium_formatter_turn_llm_calls",
        "LLM calls started by one Formatter turn.",
        buckets=(1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 8.0),
    )
    # The deadline changed the answer: a repair was skipped because the turn ran out of
    # time. A turn that merely ends past its deadline is *not* counted — the ceiling is
    # only a hit when it actually dropped work (C23).
    _palatium_formatter_turn_deadline_hit_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_formatter_turn_deadline_hit_total",
        "Formatter turns whose deadline forced a repair to be skipped.",
        [],
    )
    # Denominator = every citation the provider emitted; numerator = outcome
    # "resolved". "unanchored" means the model attributed text it never wrote — a
    # grounding signal, not a rendering detail (040, W3a).
    _palatium_citation_resolution_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_citation_resolution_total",
        "Provider citations by anchor and resolution outcome (emitted vs resolved).",
        ["anchor", "outcome"],
    )
    # Denominator = every highlight request, failures included: a rate that improves
    # by refusing to answer hard quotes measures nothing (040, W3b-2).
    _palatium_citation_highlight_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_citation_highlight_total",
        "Source-highlight requests by locate outcome.",
        ["outcome"],
    )
    _palatium_answer_writer_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_answer_writer_total",
        "Turns by resolved answer writer (single-writer contract).",
        ["owner", "reason"],
    )
    # Alive: which *path* produced the user-facing answer (LLM vs deterministic owners).
    # Closed ``path`` labels only — free-form would explode cardinality (040).
    _palatium_answer_path_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_answer_path_total",
        "User-facing answers by closed production path (alive / LLM vs deterministic).",
        ["path"],
    )
    # ADR 0032 / SPEC-008 W4: Continuity-resolved answer world per turn (closed labels).
    _palatium_answer_source_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_answer_source_total",
        "Turns by Continuity AnswerSource world (ADR 0032).",
        ["source"],
    )
    _palatium_identity_route_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_identity_route_total",
        "Identity-class asks by closed route (slot card vs living overview/low-confidence).",
        ["route"],
    )
    # Which language actually supplied a shipped catalog line (ADR 0020, Slice 3). The
    # ``unresolved`` outcome is the signal the plan asks for: an unmappable locale must
    # not silently read as Russian — the line is dropped and counted here instead.
    _palatium_i18n_message_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_i18n_message_total",
        "Shipped catalog lines by resolution outcome and resolved language.",
        ["outcome", "lang"],
    )
    # Trust chrome is rendered, not generated (ADR 0022/0023, I21), so its health is a
    # catalog question: did the line exist for this locale, and did the assumption have a
    # closed basis code? ``no_catalog_copy`` for a *supported* locale is the alert (a
    # deleted key or a deploy with an incomplete catalog); ``basis_unknown`` means the
    # policy handed over a code outside ``AssumptionBasis`` and only the guarantee shipped.
    # One increment per render attempt — preview and final both count — so the alert reads
    # existence, not a ratio.
    _palatium_trust_notice_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_trust_notice_total",
        "Trust notices by kind, catalog outcome and resolved language.",
        ["kind", "outcome", "locale"],
    )
    # Seam 5 (ADR 0023): the share of turns that proceed on an assumption, measured before
    # any caching rule is reconsidered. Denominator = ``palatium_answer_writer_total``.
    _palatium_assumption_turn_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_assumption_turn_total",
        "Formatter turns whose policy disposition is default_with_mark (assumed answer).",
        [],
    )
    # Fail-closed explanation: the turn was assumed but its reason was not a closed code.
    # Label-free on purpose — the value itself must never become a time series or a log.
    _palatium_assumption_basis_unknown_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_assumption_basis_unknown_total",
        "Assumption turns whose reason code is outside the closed AssumptionBasis set.",
        [],
    )
    # Catalog health of the deterministic gap callout (I7 seam, 2026-11-25). The turn
    # reached the deterministic draft with measured ``worker_missing`` but the locale has
    # no ``grounded_missing_line``, so the explanation line is absent and the gaps ship as
    # the measured codes themselves. That is lawful (no invented prose, no English inside
    # a non-Latin answer) but incomplete: this counter is how the catalog PR proves which
    # locales still need the key first. ``locale`` folds like the trust notice (shipped
    # languages + ``other``), so a user-supplied tag cannot grow the series.
    _palatium_formatter_gap_line_missing_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_formatter_gap_line_missing_total",
        "Deterministic drafts whose locale lacks the grounded_missing_line copy.",
        ["locale"],
    )
    # A2 shadow gate (ADR-0014). The denominator is ``palatium_answer_writer_total``
    # (one series increment per resolved turn), so the ratio is "choice cards minted /
    # turns" without a second turn counter that could drift. Truth is labelled by the
    # structural source the options came from: a deterministic render emits ``ListBlock``
    # for a plain bullet list, and ``promoted_from="list"`` is exactly the promotion the
    # gate watches (baseline 2.94 % on the single-writer plan).
    _palatium_hitl_choice_cards_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_hitl_choice_cards_total",
        "Choice cards minted, by the structural source the options were promoted from.",
        ["promoted_from"],
    )
    # S-03 (020): an action tag arrived from model text on a turn whose server policy
    # expected no such action. The tag is removed, never minted into a control, so this
    # series is the only visible trace of an injection attempt. ``kind`` is the closed
    # ``ActionKind`` set plus ``unknown`` (040 cardinality).
    _palatium_hitl_tag_dropped_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_hitl_tag_dropped_total",
        "Model-authored HITL action tags removed by the server allowlist, by kind.",
        ["kind"],
    )
    # V2/D1: a link, image or bare URL that the turn's own inputs did not spell out.
    # ``reason`` is the closed StripReason set; ``surface`` keeps preview repaints from
    # being added to the document count; ``outcome`` separates what was really removed
    # from what ``observe`` mode only reported (that ratio decides the switch to
    # enforce). 040 cardinality: 5 x 2 x 2 fixed values.
    _palatium_urls_stripped_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_urls_stripped_total",
        "URLs and images seen by the link allowlist, by reason, surface and outcome.",
        ["reason", "surface", "outcome"],
    )
    # D9-2: degraded Intent turns. Six closed reasons (MASTER_PLAN §3.2.6 п.4); the 2 %-share
    # rule divides this by ``palatium_turn_duration_seconds_count``, so the series must exist
    # at zero from boot — a missing series makes ``increase()`` no-data, which is
    # indistinguishable from "nothing degraded" (T-D9e), hence the warm-up below.
    _palatium_intent_degraded_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_intent_degraded_total",
        "Turns whose Intent hop degraded, by closed reason.",
        ["reason"],
    )
    # D9-2: retry decisions, reusing the shared ``RetryOutcome`` vocabulary (no new type).
    _palatium_intent_retry_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_intent_retry_total",
        "Intent retry decisions, by outcome.",
        ["outcome"],
    )
    _palatium_expand_outcome_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_expand_outcome_total",
        "File expand quality outcomes (ok|repaired|extractive|degraded).",
        ["outcome"],
    )
    # D9-2: the label the classifier failed to produce. Raw model text never becomes a
    # label (040/020) — only "absent" vs "unknown", like the grounding-clarification bucket.
    _palatium_intent_label_defaulted_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_intent_label_defaulted_total",
        "Intent labels the parser had to default, by closed kind (absent|unknown).",
        ["kind"],
    )
    # P9 C2: task_class is a separate axis from task_kind, so its defaults get their own
    # series instead of polluting the task_kind counter. A defaulted class means the turn
    # takes the safe general path; it never becomes a refusal.
    _palatium_intent_task_class_defaulted_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_intent_task_class_defaulted_total",
        "Task classes the parser had to default, by closed kind (absent|unknown).",
        ["kind"],
    )
    # D9-2: gate events (speed) and gate duration (the 24h alert). Two series on purpose:
    # a reason label on the duration series would blind ``min_over_time`` whenever the
    # reason changed inside the window (MASTER_PLAN §3.2.7 п.2).
    #
    # The gauge is ``..._closed_state``, not ``..._closed``: ``prometheus_client`` munges
    # ``Counter("x_total")`` into family ``x`` (OpenMetrics), so a gauge literally named
    # ``palatium_intent_retry_gate_closed`` raises ``DuplicateTimeseries`` at import. A
    # custom collector that emitted the bare name was rejected: new metric machinery for a
    # suffix is worse than one honest suffix on the gauge (deviation recorded in the plan).
    _palatium_intent_retry_gate_closed_total: _PromCounter | _NoopMetric = _PromCounter(
        "palatium_intent_retry_gate_closed_total",
        "Times the Intent retry gate was evaluated closed, by closed reason.",
        ["reason"],
    )
    _palatium_intent_retry_gate_closed_state: _PromGauge | _NoopMetric = _PromGauge(
        "palatium_intent_retry_gate_closed_state",
        "1 while the Intent retry gate is closed, 0 while it is open.",
    )
except ImportError:  # pragma: no cover - fallback
    _palatium_agent_request_duration_seconds = _NoopMetric()
    _palatium_agent_errors_total = _NoopMetric()
    _palatium_agent_human_escalation_total = _NoopMetric()
    _palatium_hitl_deny_total = _NoopMetric()
    _palatium_hitl_decision_total = _NoopMetric()
    _palatium_hitl_card_replay_rejected_total = _NoopMetric()
    _palatium_hitl_tag_dropped_total = _NoopMetric()
    _palatium_urls_stripped_total = _NoopMetric()
    _palatium_turn_hop_budget_exceeded_total = _NoopMetric()
    _palatium_turn_budget_exhausted_total = _NoopMetric()
    _palatium_agent_token_usage_total = _NoopMetric()
    _palatium_agent_cost_usd_total = _NoopMetric()
    _palatium_llm_tokens_total = _NoopMetric()
    _palatium_llm_cost_usd_total = _NoopMetric()
    _palatium_subagent_cap_hits_total = _NoopMetric()
    _palatium_subagent_context_ratio = _NoopMetric()
    _palatium_llm_cost_missing_total = _NoopMetric()
    _palatium_llm_fallback_total = _NoopMetric()
    _palatium_llm_completion_outcome_total = _NoopMetric()
    _palatium_llm_call_inflight = _NoopMetric()
    _palatium_llm_call_limit = _NoopMetric()
    _palatium_rbac_denied_total = _NoopMetric()
    _palatium_tool_calls_total = _NoopMetric()
    _palatium_tool_call_duration_seconds = _NoopMetric()
    _palatium_agent_handoffs_total = _NoopMetric()
    _palatium_worker_execution_total = _NoopMetric()
    _palatium_worker_evidence_total = _NoopMetric()
    _palatium_circuit_breaker_state = _NoopMetric()
    _palatium_memory_query_duration_seconds = _NoopMetric()
    _palatium_memory_entry_size_bytes = _NoopMetric()
    _palatium_memory_embedding_failed_total = _NoopMetric()
    _palatium_memory_extract_queue_depth = _NoopMetric()
    _palatium_memory_extract_queue_lag_seconds = _NoopMetric()
    _palatium_memory_extract_dead_letter_total = _NoopMetric()
    _palatium_memory_extract_enqueue_refused_total = _NoopMetric()
    _palatium_memory_extract_skipped_total = _NoopMetric()
    _palatium_memory_extract_fact_dropped_total = _NoopMetric()
    _palatium_memory_recall_at_k = _NoopMetric()
    _palatium_memory_promote_errors_total = _NoopMetric()
    _palatium_memory_promote_blocked_pii_total = _NoopMetric()
    _palatium_memory_recall_source_total = _NoopMetric()
    _palatium_memory_notes_block_total = _NoopMetric()
    _palatium_memory_trust_upgrade_total = _NoopMetric()
    _palatium_memory_origin_ceiling_total = _NoopMetric()
    _palatium_prompt_cache_hint_total = _NoopMetric()
    _palatium_prompt_cache_tokens_total = _NoopMetric()
    _palatium_attachment_sticky_total = _NoopMetric()
    _palatium_context_tokens_used = _NoopMetric()
    _palatium_audit_write_failures_total = _NoopMetric()
    _palatium_secret_redactions_total = _NoopMetric()
    _palatium_pii_detected_total = _NoopMetric()
    _palatium_constitution_violation_total = _NoopMetric()
    _palatium_attachment_parse_total = _NoopMetric()
    _palatium_attachment_read_total = _NoopMetric()
    _palatium_vision_image_total = _NoopMetric()
    _palatium_utf8_decode_failures_total = _NoopMetric()
    _palatium_code_execute_outcome_total = _NoopMetric()
    _palatium_code_execute_duration_seconds = _NoopMetric()
    _palatium_turn_duration_seconds = _NoopMetric()
    _palatium_llm_ttft_seconds = _NoopMetric()
    _palatium_sse_ttft_seconds = _NoopMetric()
    _palatium_sse_first_block_seconds = _NoopMetric()
    _palatium_sse_layout_shift_total = _NoopMetric()
    _palatium_sse_answer_mismatch_total = _NoopMetric()
    _palatium_writer_tier_noop_total = _NoopMetric()
    _palatium_cache_hit_total = _NoopMetric()
    _palatium_cache_miss_total = _NoopMetric()
    _palatium_grounding_mode_total = _NoopMetric()
    _palatium_grounding_degraded_total = _NoopMetric()
    _palatium_grounding_required_empty_total = _NoopMetric()
    _palatium_grounding_satisfied_total = _NoopMetric()
    _palatium_grounding_flag_off_total = _NoopMetric()
    _palatium_grounding_latency_seconds = _NoopMetric()
    _palatium_grounding_rollout_total = _NoopMetric()
    _palatium_grounding_hallucination_total = _NoopMetric()
    _palatium_grounding_judge_runs_total = _NoopMetric()
    _palatium_judge_score = _NoopMetric()
    _palatium_judge_failed_total = _NoopMetric()
    _palatium_grounding_judge_failed_total = _NoopMetric()
    _palatium_grounding_clarification_total = _NoopMetric()
    _palatium_grounding_empty_corpus_total = _NoopMetric()
    _palatium_memory_trust_downgrade_blocked_total = _NoopMetric()
    _palatium_memory_rewrite_hints_dropped_total = _NoopMetric()
    _palatium_memory_verified_ceiling_total = _NoopMetric()
    _palatium_memory_verified_reconfirm_due = _NoopMetric()
    _palatium_memory_verified_reconfirm_suppressed = _NoopMetric()
    _palatium_memory_clear_threads = _NoopMetric()
    _palatium_memory_clear_thread_cap_total = _NoopMetric()
    _palatium_memory_residual_thread_rows = _NoopMetric()
    _palatium_memory_graph_redacted_total = _NoopMetric()
    _palatium_memory_graph_retention_deleted_total = _NoopMetric()
    _palatium_memory_graph_fallback_total = _NoopMetric()
    _palatium_memory_graph_backend = _NoopMetric()
    _palatium_formatter_turn_llm_calls = _NoopMetric()
    _palatium_formatter_turn_deadline_hit_total = _NoopMetric()
    _palatium_transform_total = _NoopMetric()
    _palatium_response_shape_total = _NoopMetric()
    _palatium_answer_writer_total = _NoopMetric()
    _palatium_answer_path_total = _NoopMetric()
    _palatium_answer_source_total = _NoopMetric()
    _palatium_identity_route_total = _NoopMetric()
    _palatium_i18n_message_total = _NoopMetric()
    _palatium_hitl_choice_cards_total = _NoopMetric()
    _palatium_content_lint_findings_total = _NoopMetric()
    _palatium_motive_attribution_total = _NoopMetric()
    _palatium_citation_resolution_total = _NoopMetric()
    _palatium_citation_highlight_total = _NoopMetric()
    _palatium_formatter_schema_total = _NoopMetric()
    _palatium_formatter_partial_block_total = _NoopMetric()
    _palatium_formatter_locale_repair_total = _NoopMetric()
    _palatium_formatter_gap_line_missing_total = _NoopMetric()
    _palatium_formatter_icon_coverage = _NoopMetric()
    _palatium_intent_degraded_total = _NoopMetric()
    _palatium_intent_retry_total = _NoopMetric()
    _palatium_expand_outcome_total = _NoopMetric()
    _palatium_intent_label_defaulted_total = _NoopMetric()
    _palatium_intent_task_class_defaulted_total = _NoopMetric()
    _palatium_intent_retry_gate_closed_total = _NoopMetric()
    _palatium_intent_retry_gate_closed_state = _NoopMetric()


@dataclass
class AgentMetrics:
    """Потокобезопасный сборщик метрик агентов."""

    _lock: Lock = field(default_factory=Lock, repr=False)
    _node_executions: dict[tuple[str, str], int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _errors: dict[tuple[str, str], int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _escalations: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _hitl_denies: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _hitl_decisions: dict[tuple[str, str], int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _intent_degraded: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _intent_retries: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _extract_refusals: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _extract_skips: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _extract_fact_drops: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _notes_block_outcomes: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _lint_findings: dict[tuple[str, str], int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _response_shapes: dict[tuple[str, str], int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _answer_sources: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _schema_outcomes: dict[tuple[str, str], int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _answer_mismatches: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _writer_tier_noops: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _partial_blocks: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _locale_repairs: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _gap_line_missing: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _grounding_empty_corpus: dict[tuple[str, str], int] = field(
        default_factory=lambda: defaultdict(int),
        repr=False,
    )
    _memory_trust_downgrades_blocked: int = field(default=0, repr=False)
    _memory_verified_ceiling_hits: int = field(default=0, repr=False)
    _memory_verified_reconfirm_due: int = field(default=-1, repr=False)
    _memory_verified_reconfirm_suppressed: int = field(default=-1, repr=False)
    _memory_clear_threads: int = field(default=-1, repr=False)
    _memory_clear_thread_cap_hits: int = field(default=0, repr=False)
    _memory_residual_thread_rows: int = field(default=-1, repr=False)
    _memory_graph_redacted: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _memory_embedding_failed: dict[tuple[str, str], int] = field(
        default_factory=lambda: defaultdict(int),
        repr=False,
    )
    _memory_graph_fallback: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _memory_graph_backend: tuple[str, str] | None = field(default=None, repr=False)
    _memory_graph_retention_deleted: int = field(default=0, repr=False)
    _memory_rewrite_hints_dropped: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _icon_coverage_samples: list[float] = field(default_factory=list, repr=False)
    _citation_outcomes: dict[tuple[str, str], int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _highlight_outcomes: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _judge_scores: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _judge_failures: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _rbac_denies: dict[tuple[str, str], int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _agent_handoffs: dict[tuple[str, str, str], int] = field(
        default_factory=lambda: defaultdict(int),
        repr=False,
    )
    _worker_executions: dict[tuple[str, str], int] = field(
        default_factory=lambda: defaultdict(int),
        repr=False,
    )
    _worker_evidence: dict[tuple[str, str], int] = field(
        default_factory=lambda: defaultdict(int),
        repr=False,
    )
    _llm_tokens: dict[tuple[str, str, str], int] = field(
        default_factory=lambda: defaultdict(int),
        repr=False,
    )
    _llm_cost_usd: dict[tuple[str, str], float] = field(
        default_factory=lambda: defaultdict(float),
        repr=False,
    )
    _subagent_cap_hits: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _subagent_context_ratios: dict[tuple[str, str], list[float]] = field(
        default_factory=lambda: defaultdict(list),
        repr=False,
    )
    _context_tokens: dict[str, int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _secret_redactions: dict[tuple[str, str], int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _pii_detections: dict[tuple[str, str], int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _constitution_violations: dict[tuple[str, str], int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _attachment_parses: dict[tuple[str, str], int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _input_screens: dict[tuple[str, str], int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _attachment_reads: dict[tuple[str, str, str, str], int] = field(
        default_factory=lambda: defaultdict(int),
        repr=False,
    )
    _vision_images: dict[tuple[str, str], int] = field(default_factory=lambda: defaultdict(int), repr=False)
    _trust_notices: dict[tuple[str, str, str], int] = field(
        default_factory=lambda: defaultdict(int),
        repr=False,
    )
    _assumption_turns: int = field(default=0, repr=False)
    _assumption_basis_unknown: int = field(default=0, repr=False)
    _formatter_turn_calls: list[int] = field(default_factory=list, repr=False)
    _formatter_turn_deadline_hits: int = field(default=0, repr=False)

    def record_node_execution(
        self,
        agent_type: str,
        node_name: str,
        *,
        duration_seconds: float = 0.0,
    ) -> None:
        with self._lock:
            self._node_executions[(agent_type, node_name)] += 1
        safe_duration = max(0.0, float(duration_seconds))
        _palatium_agent_request_duration_seconds.labels(agent_type=agent_type, node_name=node_name).observe(safe_duration)

    def record_error(self, agent_type: str, error_type: str) -> None:
        with self._lock:
            self._errors[(agent_type, error_type)] += 1
        _palatium_agent_errors_total.labels(agent_type=agent_type, error_type=error_type).inc()

    def record_human_escalation(self, reason: str) -> None:
        with self._lock:
            self._escalations[reason] += 1
        _palatium_agent_human_escalation_total.labels(reason=reason).inc()

    def record_hitl_deny(self, reason: str) -> None:
        safe = (reason or "unknown").strip()[:64] or "unknown"
        with self._lock:
            self._hitl_denies[safe] += 1
        _palatium_hitl_deny_total.labels(reason=safe).inc()

    def record_hitl_decision(self, *, outcome: str, purpose: str) -> None:
        """Count one human resolve. Labels are closed sets — never card/tool/user text."""
        safe_outcome = outcome if outcome in _HITL_DECISION_OUTCOMES else "other"
        safe_purpose = purpose if purpose in _HITL_DECISION_PURPOSES else "unknown"
        with self._lock:
            self._hitl_decisions[(safe_outcome, safe_purpose)] += 1
        _palatium_hitl_decision_total.labels(outcome=safe_outcome, purpose=safe_purpose).inc()

    def hitl_decision_count(self, *, outcome: str, purpose: str) -> int:
        with self._lock:
            return self._hitl_decisions[(outcome, purpose)]

    def record_hitl_replay_rejected(self) -> None:
        _palatium_hitl_card_replay_rejected_total.inc()

    # --- D9-2 Intent retry / degradation ------------------------------------------------
    # Every write goes through a closed-set map built from ``get_args`` (T-D9b): an unknown
    # label is dropped instead of minting a new Prometheus series (040), and a forgotten
    # reason in the ``Literal`` is caught by the warm-up rather than by a silent gap.

    def record_intent_degraded(self, reason: IntentDegradedReason) -> None:
        if reason not in _INTENT_DEGRADED_REASONS:
            return
        with self._lock:
            self._intent_degraded[reason] += 1
        _palatium_intent_degraded_total.labels(reason=reason).inc()

    def record_intent_retry(self, outcome: RetryOutcome) -> None:
        if outcome not in _RETRY_OUTCOMES:
            return
        with self._lock:
            self._intent_retries[outcome] += 1
        _palatium_intent_retry_total.labels(outcome=outcome).inc()

    def record_expand_outcome(self, outcome: str) -> None:
        """Expand gate outcome: ok | repaired (LLM explain) | extractive | degraded."""
        if outcome not in _EXPAND_OUTCOMES:
            return
        _palatium_expand_outcome_total.labels(outcome=outcome).inc()

    def record_intent_label_defaulted(self, kind: IntentLabelDefaultedKind) -> None:
        if kind not in _INTENT_LABEL_DEFAULTED_KINDS:
            return
        _palatium_intent_label_defaulted_total.labels(kind=kind).inc()

    def record_intent_task_class_defaulted(self, kind: IntentLabelDefaultedKind) -> None:
        if kind not in _INTENT_LABEL_DEFAULTED_KINDS:
            return
        _palatium_intent_task_class_defaulted_total.labels(kind=kind).inc()

    def record_intent_retry_gate_closed(self, reason: IntentRetryGateReason) -> None:
        """Events of a closed gate; the caller also sets the 0/1 gauge."""
        if reason not in _INTENT_RETRY_GATE_REASONS:
            return
        _palatium_intent_retry_gate_closed_total.labels(reason=reason).inc()

    def set_intent_retry_gate_closed(self, *, closed: bool) -> None:
        _palatium_intent_retry_gate_closed_state.set(1 if closed else 0)

    def warm_intent_observability(self) -> None:
        """Create the D9-2 series at zero so ``increase()`` is never no-data (T-D9e).

        Idempotent (``.inc(0)`` may be called on every ``create_app``) and a no-op on
        ``_NoopMetric``, which is exactly what the dev/test fallback returns.
        """
        for reason in sorted(_INTENT_DEGRADED_REASONS):
            _palatium_intent_degraded_total.labels(reason=reason).inc(0)
        for outcome in sorted(_RETRY_OUTCOMES):
            _palatium_intent_retry_total.labels(outcome=outcome).inc(0)
        for kind in sorted(_INTENT_LABEL_DEFAULTED_KINDS):
            _palatium_intent_label_defaulted_total.labels(kind=kind).inc(0)
            _palatium_intent_task_class_defaulted_total.labels(kind=kind).inc(0)
        for gate_reason in sorted(_INTENT_RETRY_GATE_REASONS):
            _palatium_intent_retry_gate_closed_total.labels(reason=gate_reason).inc(0)
        _palatium_intent_retry_gate_closed_state.set(0)

    def record_rbac_denied(self, agent_type: str, tool_name: str) -> None:
        safe_type = (agent_type or "unknown").strip()[:64] or "unknown"
        safe_tool = (tool_name or "unknown").strip()[:128] or "unknown"
        with self._lock:
            self._rbac_denies[(safe_type, safe_tool)] += 1
        _palatium_rbac_denied_total.labels(agent_type=safe_type, tool_name=safe_tool).inc()
        self.record_tool_call(agent_type=safe_type, tool_name=safe_tool, outcome="denied")

    def record_tool_call(
        self,
        *,
        agent_type: str,
        tool_name: str,
        outcome: str,
        duration_seconds: float | None = None,
    ) -> None:
        """Count ToolExecutor outcomes; observe duration for allowed handler runs."""
        safe_type = (agent_type or "unknown").strip()[:64] or "unknown"
        safe_tool = (tool_name or "unknown").strip()[:128] or "unknown"
        safe_outcome = outcome if outcome in {"success", "error", "denied"} else "error"
        _palatium_tool_calls_total.labels(
            agent_type=safe_type,
            tool_name=safe_tool,
            outcome=safe_outcome,
        ).inc()
        if duration_seconds is not None and safe_outcome != "denied":
            safe_duration = max(0.0, float(duration_seconds))
            _palatium_tool_call_duration_seconds.labels(
                agent_type=safe_type,
                tool_name=safe_tool,
                outcome=safe_outcome,
            ).observe(safe_duration)

    def record_agent_handoff(self, *, from_node: str, to_node: str, reason: str) -> None:
        """Count coordinator edge decisions (040 handoff observability)."""
        from palatium_ai.core.types.agent_observability import coerce_handoff_reason

        safe_from = (from_node or "unknown").strip()[:64] or "unknown"
        safe_to = (to_node or "unknown").strip()[:64] or "unknown"
        safe_reason = coerce_handoff_reason(reason)
        with self._lock:
            self._agent_handoffs[(safe_from, safe_to, safe_reason)] += 1
        _palatium_agent_handoffs_total.labels(
            from_node=safe_from,
            to_node=safe_to,
            reason=safe_reason,
        ).inc()

    def record_worker_execution(self, *, worker_kind: str, status: str) -> None:
        """Surface ``worker_kind`` from the execution slot into metrics (not object-only)."""
        from palatium_ai.core.types.agent_observability import coerce_worker_status

        safe_kind = (worker_kind or "unknown").strip()[:32] or "unknown"
        safe_status = coerce_worker_status(status)
        with self._lock:
            self._worker_executions[(safe_kind, safe_status)] += 1
        _palatium_worker_execution_total.labels(worker_kind=safe_kind, status=safe_status).inc()

    def record_worker_evidence(self, *, worker_kind: str, outcome: str) -> None:
        """Count what a worker's *success* was actually backed by (I1, SLO-B1)."""
        from palatium_ai.core.types.agent_observability import coerce_worker_evidence_outcome

        safe_kind = (worker_kind or "unknown").strip()[:32] or "unknown"
        safe_outcome = coerce_worker_evidence_outcome(outcome)
        with self._lock:
            self._worker_evidence[(safe_kind, safe_outcome)] += 1
        _palatium_worker_evidence_total.labels(worker_kind=safe_kind, outcome=safe_outcome).inc()

    def worker_evidence_count(self, *, worker_kind: str, outcome: str) -> int:
        with self._lock:
            return self._worker_evidence[(worker_kind, outcome)]

    def agent_handoff_count(self, *, from_node: str, to_node: str, reason: str) -> int:
        with self._lock:
            return self._agent_handoffs[(from_node, to_node, reason)]

    def worker_execution_count(self, *, worker_kind: str, status: str) -> int:
        with self._lock:
            return self._worker_executions[(worker_kind, status)]

    def handoff_total(self) -> int:
        with self._lock:
            return sum(self._agent_handoffs.values())

    def recorded_handoff_reasons(self) -> set[str]:
        with self._lock:
            return {reason for (_, _, reason) in self._agent_handoffs}

    def recorded_worker_statuses(self) -> set[str]:
        with self._lock:
            return {status for (_, status) in self._worker_executions}

    def rbac_denied_count(self, agent_type: str, tool_name: str) -> int:
        with self._lock:
            return self._rbac_denies[(agent_type, tool_name)]

    def hitl_deny_count(self, reason: str) -> int:
        with self._lock:
            return self._hitl_denies[reason]

    @staticmethod
    def hitl_decision_outcome_for_action(*, action_id: str, action_kind: str | None = None) -> str:
        """Map a resolved action to the closed decision outcome (H1)."""
        kind = (action_kind or "").strip().lower()
        action = (action_id or "").strip().lower()
        if kind in {"approve", "confirm"} or action in {"approve", "confirm"}:
            return "approve"
        if kind == "reject" or action in {"reject", "deny"}:
            return "deny"
        if kind == "dismiss" or action == "dismiss":
            return "dismiss"
        return "other"

    def grounding_empty_corpus_count(self, *, grounding: str, outcome: str) -> int:
        with self._lock:
            return self._grounding_empty_corpus[(grounding, outcome)]

    def record_memory_trust_downgrade_blocked(self) -> None:
        """One write tried to demote ``verified`` memory to ``inferred``; verified kept."""
        with self._lock:
            self._memory_trust_downgrades_blocked += 1
        _palatium_memory_trust_downgrade_blocked_total.inc()

    def memory_trust_downgrade_blocked_count(self) -> int:
        with self._lock:
            return self._memory_trust_downgrades_blocked

    def record_memory_verified_ceiling(self) -> None:
        """One verified write hit the absolute ceiling; the fact was demoted to inferred."""
        with self._lock:
            self._memory_verified_ceiling_hits += 1
        _palatium_memory_verified_ceiling_total.inc()

    def memory_verified_ceiling_count(self) -> int:
        with self._lock:
            return self._memory_verified_ceiling_hits

    def record_memory_verified_reconfirm_due(self, *, due: int) -> None:
        """Publish the report's count of verified facts nearing their ceiling.

        A gauge, not a counter: the number goes down when a human re-confirms or when the
        fact is demoted, and a monotonic series would hide both. ``-1`` before the first
        report distinguishes "never measured" from "measured, nothing due". A measured
        report also clears the suppression flag.
        """
        value = max(0, int(due))
        with self._lock:
            self._memory_verified_reconfirm_due = value
            self._memory_verified_reconfirm_suppressed = 0
        _palatium_memory_verified_reconfirm_due.set(value)
        _palatium_memory_verified_reconfirm_suppressed.set(0)

    def record_memory_verified_reconfirm_suppressed(self) -> None:
        """Publish "withheld: cohort below the k-anonymity floor" — not a measured zero.

        The count gauge is reset to ``0`` so a naive ``due > 0`` alert cannot fire, and the
        suppression gauge carries the actual state; the in-process count returns to ``-1``
        ("unknown"), never to ``0`` ("measured, nothing due").
        """
        with self._lock:
            self._memory_verified_reconfirm_due = -1
            self._memory_verified_reconfirm_suppressed = 1
        _palatium_memory_verified_reconfirm_due.set(0)
        _palatium_memory_verified_reconfirm_suppressed.set(1)

    def memory_verified_reconfirm_due(self) -> int:
        """Last published count (``-1`` when no report has run or the count was withheld)."""
        with self._lock:
            return self._memory_verified_reconfirm_due

    def memory_verified_reconfirm_suppressed(self) -> int:
        """``1`` when the last report withheld its count, ``0`` when published, ``-1`` before."""
        with self._lock:
            return self._memory_verified_reconfirm_suppressed

    def record_memory_clear_threads(self, *, threads: int, truncated: bool) -> int:
        """Publish one approved clear: buckets walked, and whether the cap cut the list.

        Returns the count actually walked so the caller can log the same number it
        published. ``-1`` is not an outcome here: a clear always walks zero or more
        buckets, and "not measured" would mean the approval never ran.
        """
        walked = max(0, int(threads))
        with self._lock:
            self._memory_clear_threads = walked
            if truncated:
                self._memory_clear_thread_cap_hits += 1
        _palatium_memory_clear_threads.set(walked)
        if truncated:
            _palatium_memory_clear_thread_cap_total.inc()
        return walked

    def memory_clear_threads(self) -> int:
        """Buckets walked by the last approved clear (``-1`` before the first one)."""
        with self._lock:
            return self._memory_clear_threads

    def memory_clear_thread_cap_count(self) -> int:
        """Approved clears that hit ``MAX_CLEAR_THREADS`` since process start."""
        with self._lock:
            return self._memory_clear_thread_cap_hits

    def record_memory_residual_thread_rows(self, *, rows: int) -> None:
        """Publish the report's count of thread-owned rows with no ``sessions`` row.

        A gauge, not a counter: retention deleting a stranded bucket lowers the number, and
        a monotonic series would hide the fix. ``-1`` stays "never measured" — a report that
        did not run must not look like a measured zero.
        """
        value = max(0, int(rows))
        with self._lock:
            self._memory_residual_thread_rows = value
        _palatium_memory_residual_thread_rows.set(value)

    def memory_residual_thread_rows(self) -> int:
        """Last published residual-row count (``-1`` before the first report)."""
        with self._lock:
            return self._memory_residual_thread_rows

    def record_memory_graph_redacted(self, *, reason: str, count: int) -> None:
        """Count MemoryFact nodes whose text was replaced, labelled by a closed reason set.

        ``count <= 0`` records nothing: a retention pass that found no due node is not a
        redaction, and a zero increment would only add noise to a counter.

        The counter is **action-scoped**: a repeated ``forget`` of an already-marked key
        matches again (``expire_fact`` returns «matched», not «changed») and counts again.
        That is one increment per user action, never a loop, so the series stays bounded.
        """
        if count <= 0:
            return
        label = reason if reason in _MEMORY_GRAPH_REDACT_REASONS else "other"
        with self._lock:
            self._memory_graph_redacted[label] += count
        _palatium_memory_graph_redacted_total.labels(reason=label).inc(count)

    def memory_graph_redacted_count(self, reason: str) -> int:
        label = reason if reason in _MEMORY_GRAPH_REDACT_REASONS else "other"
        with self._lock:
            return self._memory_graph_redacted.get(label, 0)

    def record_memory_graph_retention_deleted(self, *, count: int) -> None:
        """Count nodes the retention class deleted after the anonymize grace window."""
        if count <= 0:
            return
        with self._lock:
            self._memory_graph_retention_deleted += count
        _palatium_memory_graph_retention_deleted_total.inc(count)

    def memory_graph_retention_deleted_count(self) -> int:
        with self._lock:
            return self._memory_graph_retention_deleted

    def record_memory_rewrite_hint_dropped(self, *, source: str) -> None:
        """One budgeted hint withheld from the rewritten ask, labelled by closed source."""
        label = source if source in _MEMORY_HINT_SOURCES else "other"
        with self._lock:
            self._memory_rewrite_hints_dropped[label] += 1
        _palatium_memory_rewrite_hints_dropped_total.labels(source=label).inc()

    def memory_rewrite_hints_dropped_count(self, source: str) -> int:
        label = source if source in _MEMORY_HINT_SOURCES else "other"
        with self._lock:
            return self._memory_rewrite_hints_dropped.get(label, 0)

    def record_turn_hop_budget_exceeded(self) -> None:
        _palatium_turn_hop_budget_exceeded_total.inc()

    def record_turn_budget_exhausted(self, *, axis: str, mode: str) -> None:
        """Count one refusal on the pre-send guard, labelled by axis and enforcement mode."""
        safe_axis = (axis or "calls").strip()[:16] or "calls"
        safe_mode = (mode or "enforce").strip()[:16] or "enforce"
        _palatium_turn_budget_exhausted_total.labels(axis=safe_axis, mode=safe_mode).inc()

    def record_grounding_mode(self, mode: str) -> None:
        safe = (mode or "optional").strip()[:32] or "optional"
        _palatium_grounding_mode_total.labels(mode=safe).inc()

    def record_grounding_degraded(self, mode: str = "optional") -> None:
        safe = (mode or "optional").strip()[:32] or "optional"
        _palatium_grounding_degraded_total.labels(mode=safe).inc()

    def record_grounding_required_empty(self) -> None:
        _palatium_grounding_required_empty_total.inc()

    def record_grounding_empty_corpus(self, *, grounding: str, outcome: str) -> None:
        """Count an empty scope by mode and the decision it took (stub/degrade/clarify).

        This is an *observation*, not an error: an empty scope is an accepted outcome.
        Labelled so the accepted ``required`` + ``clarify`` frequency is ``count{grounding=required, outcome=clarify}``
        while the denominator (how often an empty scope is seen at all) stays visible.
        """
        safe_grounding = (grounding or "optional").strip()[:32] or "optional"
        safe_outcome = outcome if outcome in {"stub", "degrade_reason", "clarify"} else "other"
        with self._lock:
            self._grounding_empty_corpus[(safe_grounding, safe_outcome)] += 1
        _palatium_grounding_empty_corpus_total.labels(grounding=safe_grounding, outcome=safe_outcome).inc()

    def record_grounding_satisfied(self, mode: str = "optional") -> None:
        safe = (mode or "optional").strip()[:32] or "optional"
        _palatium_grounding_satisfied_total.labels(mode=safe).inc()

    def record_grounding_flag_off(self) -> None:
        _palatium_grounding_flag_off_total.inc()

    def record_grounding_rollout(self, *, enabled: bool) -> None:
        _palatium_grounding_rollout_total.labels(enabled="true" if enabled else "false").inc()

    def record_grounding_hallucination(self) -> None:
        _palatium_grounding_hallucination_total.inc()

    def record_grounding_judge_run(self) -> None:
        _palatium_grounding_judge_runs_total.inc()

    def record_grounding_judge_failed(self) -> None:
        _palatium_grounding_judge_failed_total.inc()

    def record_judge_score(self, *, dimension: str, score: float) -> None:
        """One decomposed-judge verdict; the dimension label is the closed axis set."""
        safe = (dimension or "unknown").strip()[:32] or "unknown"
        _palatium_judge_score.labels(dimension=safe).observe(min(max(float(score), 0.0), 1.0))
        with self._lock:
            self._judge_scores[safe] += 1

    def record_judge_failed(self, *, dimension: str) -> None:
        """A judge call produced no score: that axis is unmeasured (never a pass)."""
        safe = (dimension or "unknown").strip()[:32] or "unknown"
        _palatium_judge_failed_total.labels(dimension=safe).inc()
        with self._lock:
            self._judge_failures[safe] += 1

    def judge_score_count(self, dimension: str) -> int:
        with self._lock:
            return self._judge_scores[dimension]

    def judge_failure_count(self, dimension: str) -> int:
        with self._lock:
            return self._judge_failures[dimension]

    def record_grounding_clarification(self, *, query_hash: str, len_bucket: str) -> None:
        safe_hash = (query_hash or "empty").strip()[:16] or "empty"
        safe_bucket = (len_bucket or "empty").strip()[:16] or "empty"
        _palatium_grounding_clarification_total.labels(
            query_hash=safe_hash,
            len_bucket=safe_bucket,
        ).inc()

    def record_transform(self, *, kind: str) -> None:
        """Count requested prior-content transformation kind (none/restructure/…)."""
        safe = (kind or "none").strip()[:32] or "none"
        _palatium_transform_total.labels(kind=safe).inc()

    def record_response_shape(self, *, shape: str, outcome: str) -> None:
        """Count the requested shape (outcome=requested) and whether it was met.

        Closed ``outcome`` set at call sites:
        ``requested`` · ``satisfied`` · ``mismatch`` (Formatter post-check);
        ``precheck_ok`` · ``precheck_mismatch`` · ``precheck_regenerated``
        (FORMATTER_SHAPE_PRECHECK buffered path, before first block_delta);
        ``mechanical_reuse`` · ``mechanical_promote`` · ``mechanical_flatten`` ·
        ``mechanical_ok`` (0-LLM restructure path, wave 3).
        """
        safe_shape = (shape or "auto").strip()[:32] or "auto"
        safe_outcome = (outcome or "unknown").strip()[:32] or "unknown"
        with self._lock:
            self._response_shapes[(safe_shape, safe_outcome)] += 1
        _palatium_response_shape_total.labels(shape=safe_shape, outcome=safe_outcome).inc()

    def response_shape_count(self, shape: str, outcome: str) -> int:
        """In-process counter for unit tests / canary gates (wave 4)."""
        with self._lock:
            return self._response_shapes[(shape, outcome)]

    def record_answer_writer(self, *, owner: str, reason: str) -> None:
        """Count turns by resolved writer (P1a single-writer axis)."""
        safe_owner = (owner or "formatter").strip()[:32] or "formatter"
        safe_reason = (reason or "unknown").strip()[:64] or "unknown"
        _palatium_answer_writer_total.labels(owner=safe_owner, reason=safe_reason).inc()

    def record_answer_path(self, *, path: str) -> None:
        """Count the closed path that produced the user-facing answer (alive)."""
        safe = path if path in _ANSWER_PATHS else "other"
        _palatium_answer_path_total.labels(path=safe).inc()

    def record_answer_source(self, *, source: str) -> None:
        """Count Continuity AnswerSource per turn (ADR 0032 W4; closed labels only)."""
        from palatium_ai.domain.types.axes import ANSWER_SOURCES

        safe = source if source in ANSWER_SOURCES else "none"
        with self._lock:
            self._answer_sources[safe] += 1
        _palatium_answer_source_total.labels(source=safe).inc()

    def answer_source_count(self, source: str) -> int:
        """In-process counter for unit tests (W4)."""
        with self._lock:
            return self._answer_sources[source]

    def record_identity_route(self, *, route: str) -> None:
        """Count identity-class asks by slot-card vs living path (alive 2026-12-02)."""
        safe = route if route in _IDENTITY_ROUTES else "living_overview"
        _palatium_identity_route_total.labels(route=safe).inc()

    def record_hitl_choice_cards(self, *, promoted_from: str) -> None:
        """Shadow gate for A2: how often a turn mints a choice card, and from what.

        Observation only — nothing in the turn changes. Divide by
        ``palatium_answer_writer_total`` to get cards-per-turn; ``promoted_from="list"``
        isolates the ``ListBlock`` → menu promotion the grounded renderer could increase.
        """
        safe_source = (promoted_from or "none").strip()[:16] or "none"
        _palatium_hitl_choice_cards_total.labels(promoted_from=safe_source).inc()

    def record_hitl_tag_dropped(self, *, kind: str) -> None:
        """Count a model-authored action tag removed by the server allowlist (S-03).

        A non-zero series means a turn produced a control it had no right to produce:
        an injected document, or a prompt that invites tags on non-review turns.
        """
        safe_kind = kind if kind in _HITL_ACTION_KINDS else "unknown"
        _palatium_hitl_tag_dropped_total.labels(kind=safe_kind).inc()

    def record_urls_stripped(self, *, reason: str, surface: str, outcome: str) -> None:
        """Count a URL or image the link allowlist saw (V2/D1).

        ``reason`` is the closed ``StripReason`` set (``not_in_allowlist``, ``scheme``,
        ``userinfo``, ``label_mismatch``, ``image``); ``surface`` separates the stream
        preview from the finished document, because the preview paints the same text
        once and summing the two would inflate the count; ``outcome`` says whether the
        occurrence was really removed (``stripped``) or only reported because the turn
        ran in ``observe`` mode (``observed``).

        A non-zero ``observed`` ratio for ``not_in_allowlist`` is the measurement that
        decides the switch to prose enforcement: it is the share of legitimate prose
        addresses (usually quoted from a search/MCP result) the allowlist would cut.
        """
        safe_reason = (reason or "unknown").strip()[:32] or "unknown"
        safe_surface = (surface or "unknown").strip()[:16] or "unknown"
        safe_outcome = (outcome or "unknown").strip()[:16] or "unknown"
        _palatium_urls_stripped_total.labels(
            reason=safe_reason,
            surface=safe_surface,
            outcome=safe_outcome,
        ).inc()

    def record_content_lint_finding(self, *, rule: str, severity: str) -> None:
        """Count a deterministic ContentDocument defect; the answer is not changed."""
        safe_rule = (rule or "unknown").strip()[:64] or "unknown"
        safe_severity = (severity or "warning").strip()[:16] or "warning"
        with self._lock:
            self._lint_findings[(safe_rule, safe_severity)] += 1
        _palatium_content_lint_findings_total.labels(rule=safe_rule, severity=safe_severity).inc()

    def content_lint_finding_count(self, rule: str, severity: str) -> int:
        with self._lock:
            return self._lint_findings[(rule, severity)]

    def record_i18n_message(self, *, outcome: str, lang: str) -> None:
        """Count one shipped catalog line by where its wording came from (ADR 0020).

        ``unresolved`` means the locale mapped to no language: the caller drops the line
        (honest silence) and this series is how often that happens — silence must be
        visible, not inferred from a Russian sentence nobody asked for.
        """
        safe_outcome = outcome if outcome in _I18N_OUTCOMES else "unknown"
        safe_lang = lang if lang in _I18N_LANGS else "other"
        _palatium_i18n_message_total.labels(outcome=safe_outcome, lang=safe_lang).inc()

    def record_trust_notice(self, *, kind: TrustNoticeKind, outcome: TrustNoticeOutcome, locale: str) -> None:
        """Count one trust-notice render by axis, catalog outcome and resolved language.

        The only open label is ``locale`` (it can come from the user's tag), and it is
        folded into ``other`` unless the language is one we actually ship. ``kind`` and
        ``outcome`` are typed at the single call site, so a new series needs a code change
        and a test, not a typo.
        """
        language = _locale_label(locale)
        _palatium_trust_notice_total.labels(kind=kind, outcome=outcome, locale=language).inc()
        with self._lock:
            self._trust_notices[(kind, outcome, language)] += 1

    def trust_notice_count(self, kind: str, outcome: str, locale: str) -> int:
        # ``.get`` and not ``[...]``: this mirror dict is a ``defaultdict``, so a read would
        # mint a series and ``trust_notice_labels()`` would report a label no turn emitted —
        # exactly what the closed-set assertion is meant to catch.
        with self._lock:
            return self._trust_notices.get((kind, outcome, locale), 0)

    def trust_notice_labels(self) -> tuple[tuple[str, str, str], ...]:
        """Every series the counter has emitted (tests assert the set is closed)."""
        with self._lock:
            return tuple(self._trust_notices)

    def record_assumption_turn(self) -> None:
        """Count one Formatter turn that proceeds on a policy assumption (ADR 0023, seam 5)."""
        _palatium_assumption_turn_total.inc()
        with self._lock:
            self._assumption_turns += 1

    def assumption_turn_count(self) -> int:
        with self._lock:
            return self._assumption_turns

    def record_assumption_basis_unknown(self) -> None:
        """Count an assumed turn whose reason was outside ``AssumptionBasis`` (fail closed)."""
        _palatium_assumption_basis_unknown_total.inc()
        with self._lock:
            self._assumption_basis_unknown += 1

    def assumption_basis_unknown_count(self) -> int:
        with self._lock:
            return self._assumption_basis_unknown

    def record_motive_attribution(self, *, outcome: str) -> None:
        """Count one fabricated-motive edit by what it did to the answer (C6).

        Closed set: ``stripped`` (the sentence was dropped, the rest of the answer
        stayed) and ``emptied`` (nothing factual remained, the block was dropped).
        An unknown label is counted as ``unknown`` instead of creating an open series.
        """
        safe_outcome = outcome if outcome in _MOTIVE_ATTRIBUTION_OUTCOMES else "unknown"
        _palatium_motive_attribution_total.labels(outcome=safe_outcome).inc()

    def record_formatter_schema(self, *, path: FormatterGenerationPath, outcome: FormatterSchemaOutcome) -> None:
        """Count one generation attempt by contract and schema verdict (W0b).

        The schema-validity rate is ``valid / (valid + invalid)``. ``incomplete`` (a
        length stop) carries no schema verdict — the JSON was cut by the ceiling, not
        produced wrong by the model — so it stays out of the ratio and is read as a
        budget-calibration signal instead (ADR-0015). ``unsupported`` carries no verdict
        and ``empty_blocks`` is a content defect, not a schema failure — folding any of
        them into the ratio would hide the real signal (040).
        Transport failures are counted by ``record_error``, not here.
        """
        _palatium_formatter_schema_total.labels(path=path, outcome=outcome).inc()
        with self._lock:
            self._schema_outcomes[(path, outcome)] += 1

    def formatter_schema_count(self, path: str, outcome: str) -> int:
        with self._lock:
            return self._schema_outcomes[(path, outcome)]

    def record_partial_block(self, *, outcome: PartialBlockOutcome) -> None:
        """Count a streamed block that produced no typed frame (structured preview)."""
        _palatium_formatter_partial_block_total.labels(outcome=outcome).inc()
        with self._lock:
            self._partial_blocks[outcome] += 1

    def partial_block_count(self, outcome: str) -> int:
        with self._lock:
            return self._partial_blocks[outcome]

    def record_locale_repair(self, *, outcome: LocaleRepairOutcome) -> None:
        """Count how one cosmetic locale-repair pass ended (F1/F2).

        Four values, one decision each: ``repaired`` (the answer reached the requested
        locale), ``failed_kept_document`` (the pass did not — a parse error, a dropped
        citation anchor or an exhausted retry — so the turn kept the last valid document),
        ``skipped_budget`` (the hop-budget gate never ran it) and
        ``skipped_unsupported_block`` (the document carries a chart/widget, whose GFM
        projection loses the block type, so a cosmetic rewrite is refused). A turn whose
        locale already matched is not counted: no repair was attempted, and folding it
        into ``repaired`` would inflate the success ratio with passes that never happened.
        """
        _palatium_formatter_locale_repair_total.labels(outcome=outcome).inc()
        with self._lock:
            self._locale_repairs[outcome] += 1

    def formatter_locale_repair_count(self, outcome: str) -> int:
        # ``.get`` not ``[...]``: reading an unseen outcome must not create a series in the
        # mirror dict, or ``formatter_locale_repair_labels`` would report labels the counter
        # never emitted and the closed-set test below would pass on a lie.
        with self._lock:
            return self._locale_repairs.get(outcome, 0)

    def formatter_locale_repair_labels(self) -> tuple[str, ...]:
        """Every outcome series the counter has emitted (tests assert the set is closed)."""
        with self._lock:
            return tuple(self._locale_repairs)

    def record_gap_line_missing(self, *, locale: str) -> None:
        """Count a deterministic draft whose locale has no ``grounded_missing_line`` (I7 seam).

        The gaps still reach the user as the measured codes in a warning callout, so this
        is not silence — it is a missing *explanation*. The label follows the trust-notice
        rule: the shipped languages keep their own series and everything else folds into
        ``other``, so the cardinality stays fixed while the catalog PR works locale by
        locale.
        """
        safe_locale = _locale_label(locale)
        _palatium_formatter_gap_line_missing_total.labels(locale=safe_locale).inc()
        with self._lock:
            self._gap_line_missing[safe_locale] += 1

    def gap_line_missing_count(self, locale: str) -> int:
        # Same reason as ``formatter_locale_repair_count``: a read must not mint a series.
        with self._lock:
            return self._gap_line_missing.get(locale, 0)

    def gap_line_missing_labels(self) -> tuple[str, ...]:
        """Every locale series the counter has emitted (tests assert the set is closed)."""
        with self._lock:
            return tuple(self._gap_line_missing)

    def record_formatter_icon_coverage(self, *, with_icon: int, headings: int) -> None:
        """Observe heading-icon density after enrich (0 when the answer has no headings)."""
        ratio = 0.0 if headings <= 0 else min(max(with_icon / headings, 0.0), 1.0)
        _palatium_formatter_icon_coverage.observe(ratio)
        with self._lock:
            self._icon_coverage_samples.append(ratio)

    def formatter_icon_coverage_samples(self) -> tuple[float, ...]:
        with self._lock:
            return tuple(self._icon_coverage_samples)

    def record_formatter_turn(self, *, llm_calls: int, deadline_hit: bool) -> None:
        """Close one Formatter turn: its LLM-call count and whether the deadline bit (C23).

        Recorded once per turn in ``FormatterAgent.run``'s ``finally`` — including the
        failing turns, otherwise the expensive ones would be exactly the ones missing
        from the distribution. ``deadline_hit`` is set by the repair gates themselves, so
        a turn that ran long *without* dropping a repair is not miscounted as a hit.
        """
        calls = max(0, int(llm_calls))
        _palatium_formatter_turn_llm_calls.observe(float(calls))
        if deadline_hit:
            _palatium_formatter_turn_deadline_hit_total.inc()
        with self._lock:
            self._formatter_turn_calls.append(calls)
            self._formatter_turn_deadline_hits += int(deadline_hit)

    def formatter_turn_llm_calls(self) -> tuple[int, ...]:
        """Every turn's call count, in order (tests read the distribution)."""
        with self._lock:
            return tuple(self._formatter_turn_calls)

    def formatter_turn_deadline_hit_count(self) -> int:
        with self._lock:
            return self._formatter_turn_deadline_hits

    def record_citation_resolution(self, *, anchor: str, outcome: str) -> None:
        """Count one provider citation by anchor and resolution outcome (W3a).

        Emitted-vs-resolved is read off this counter, so every citation the provider
        returned must be counted exactly once — including the dropped ones, otherwise
        the resolution rate silently improves by dropping hard cases.
        """
        safe_anchor = (anchor or "url_only").strip()[:32] or "url_only"
        safe_outcome = (outcome or "resolved").strip()[:32] or "resolved"
        _palatium_citation_resolution_total.labels(anchor=safe_anchor, outcome=safe_outcome).inc()
        with self._lock:
            self._citation_outcomes[(safe_anchor, safe_outcome)] += 1

    def citation_resolution_count(self, anchor: str, outcome: str) -> int:
        with self._lock:
            return self._citation_outcomes[(anchor, outcome)]

    def record_citation_highlight(self, *, outcome: str) -> None:
        """Count one source-highlight request by locate outcome (W3b-2).

        Every request is counted, including ``quote_not_found`` / ``ambiguous_quote``:
        a highlight rate that only counts successes would measure the easy quotes.
        """
        safe_outcome = (outcome or "no_text").strip()[:32] or "no_text"
        _palatium_citation_highlight_total.labels(outcome=safe_outcome).inc()
        with self._lock:
            self._highlight_outcomes[safe_outcome] += 1

    def citation_highlight_count(self, outcome: str) -> int:
        with self._lock:
            return self._highlight_outcomes[outcome]

    def record_grounding_latency(
        self,
        *,
        mode: str,
        degraded: bool,
        duration_seconds: float,
    ) -> None:
        safe_mode = (mode or "optional").strip()[:32] or "optional"
        _palatium_grounding_latency_seconds.labels(
            mode=safe_mode,
            degraded="true" if degraded else "false",
        ).observe(max(0.0, float(duration_seconds)))

    @staticmethod
    def grounding_latency_buckets() -> tuple[float, ...]:
        return GROUNDING_LATENCY_BUCKETS

    def record_token_usage(
        self,
        *,
        agent_type: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float = 0.0,
        agent_name: str | None = None,
    ) -> None:
        """Token/cost series by role (``agent_type``/``agent``) **and** by agent name.

        ``agent_name`` is the concrete agent (``config.name``); ``agent_type`` stays the
        role so existing ``sum by (agent)`` queries keep their meaning. Without the name
        two agents that share a role (both context-enricher agents, ``attachment_map``)
        collapse into one cost bucket — the P2 finding of the H0 audit.
        """
        safe_agent = (agent_type or "unknown").strip()[:64] or "unknown"
        safe_name = (agent_name or safe_agent).strip()[:64] or safe_agent
        safe_model = (model or "unknown").strip()[:128] or "unknown"
        if prompt_tokens > 0:
            _palatium_agent_token_usage_total.labels(
                model=safe_model,
                agent_type=safe_agent,
                direction="prompt",
                agent_name=safe_name,
            ).inc(prompt_tokens)
            _palatium_llm_tokens_total.labels(
                agent=safe_agent,
                model=safe_model,
                direction="input",
                agent_name=safe_name,
            ).inc(prompt_tokens)
            with self._lock:
                self._llm_tokens[(safe_agent, safe_model, "input")] += prompt_tokens
        if completion_tokens > 0:
            _palatium_agent_token_usage_total.labels(
                model=safe_model,
                agent_type=safe_agent,
                direction="completion",
                agent_name=safe_name,
            ).inc(completion_tokens)
            _palatium_llm_tokens_total.labels(
                agent=safe_agent,
                model=safe_model,
                direction="output",
                agent_name=safe_name,
            ).inc(completion_tokens)
            with self._lock:
                self._llm_tokens[(safe_agent, safe_model, "output")] += completion_tokens
        if cost_usd > 0.0:
            _palatium_agent_cost_usd_total.labels(model=safe_model, direction="llm").inc(cost_usd)
            _palatium_llm_cost_usd_total.labels(agent=safe_agent, model=safe_model, agent_name=safe_name).inc(cost_usd)
            with self._lock:
                self._llm_cost_usd[(safe_agent, safe_model)] += cost_usd

    def llm_token_count(self, *, agent: str, model: str, direction: str) -> int:
        with self._lock:
            return self._llm_tokens[(agent, model, direction)]

    def llm_cost_usd(self, *, agent: str, model: str) -> float:
        with self._lock:
            return self._llm_cost_usd[(agent, model)]

    def record_subagent_cap_hit(self, *, cap: str) -> None:
        from palatium_ai.core.types.w78_observability import SUBAGENT_CAP_KINDS

        safe = cap if cap in SUBAGENT_CAP_KINDS else "max_parallel"
        with self._lock:
            self._subagent_cap_hits[safe] += 1
        _palatium_subagent_cap_hits_total.labels(cap=safe).inc()

    def subagent_cap_hit_count(self, *, cap: str) -> int:
        with self._lock:
            return self._subagent_cap_hits[cap]

    def record_subagent_context_ratio(
        self,
        *,
        parent_role: str,
        child_role: str,
        ratio: float,
    ) -> None:
        safe_parent = (parent_role or "unknown").strip()[:64] or "unknown"
        safe_child = (child_role or "unknown").strip()[:64] or "unknown"
        value = max(0.0, float(ratio))
        with self._lock:
            self._subagent_context_ratios[(safe_parent, safe_child)].append(value)
        _palatium_subagent_context_ratio.labels(
            parent_role=safe_parent,
            child_role=safe_child,
        ).observe(value)

    def subagent_context_ratios(self, *, parent_role: str, child_role: str) -> list[float]:
        with self._lock:
            return list(self._subagent_context_ratios[(parent_role, child_role)])

    def record_llm_cost_missing(self, *, reason: str) -> None:
        """Count completions where tokens > 0 but USD could not be resolved (040)."""
        safe = (reason or "unknown").strip()[:64] or "unknown"
        _palatium_llm_cost_missing_total.labels(reason=safe).inc()

    def record_llm_completion_outcome(self, *, outcome: str) -> None:
        """Count one harness completion by closed finish-reason class (040 cardinality)."""
        safe = outcome if outcome in _LLM_COMPLETION_OUTCOMES else "complete"
        _palatium_llm_completion_outcome_total.labels(outcome=safe).inc()

    def set_llm_call_inflight(self, *, in_flight: int, waiting: int, limit: int) -> None:
        """Publish Harness semaphore occupancy (in_flight / waiting) and configured limit."""
        _palatium_llm_call_inflight.labels(state="in_flight").set(max(0, int(in_flight)))
        _palatium_llm_call_inflight.labels(state="waiting").set(max(0, int(waiting)))
        _palatium_llm_call_limit.set(max(0, int(limit)))

    def record_llm_fallback(self, *, to_provider: str) -> None:
        """Count successful failovers onto a secondary LLM provider (020)."""
        safe = (to_provider or "unknown").strip()[:64] or "unknown"
        _palatium_llm_fallback_total.labels(to_provider=safe).inc()

    def record_context_tokens(self, agent_type: str, tokens: int) -> None:
        safe = (agent_type or "unknown").strip()[:64] or "unknown"
        with self._lock:
            self._context_tokens[safe] += tokens
        _palatium_context_tokens_used.labels(agent_type=safe).inc(tokens)

    def record_circuit_state(self, target: str, state_code: int) -> None:
        safe = (target or "unknown").strip()[:64] or "unknown"
        _palatium_circuit_breaker_state.labels(target=safe).set(state_code)

    def record_audit_write_failure(self) -> None:
        _palatium_audit_write_failures_total.inc()

    def record_secret_redaction(self, *, agent_type: str, stage: str) -> None:
        """Count a value masked before it could reach a model (020)."""
        safe_type = (agent_type or "unknown").strip()[:64] or "unknown"
        safe_stage = (stage or "unknown").strip()[:64] or "unknown"
        with self._lock:
            self._secret_redactions[(safe_type, safe_stage)] += 1
        _palatium_secret_redactions_total.labels(agent_type=safe_type, stage=safe_stage).inc()

    def secret_redaction_count(self, agent_type: str, stage: str) -> int:
        with self._lock:
            return self._secret_redactions[(agent_type, stage)]

    def record_pii_detected(self, *, kinds: tuple[str, ...], profile: str) -> None:
        """Count detected PII spans per class and boundary (020, 040).

        ``kinds`` come from a :class:`PiiScan` — kinds only, never the matched value,
        so the label set stays closed (six classes) and the metric cannot leak.
        """
        safe_profile = (profile or "unknown").strip()[:32] or "unknown"
        with self._lock:
            for kind in kinds:
                safe_kind = (kind or "unknown").strip()[:32] or "unknown"
                self._pii_detections[(safe_kind, safe_profile)] += 1
                _palatium_pii_detected_total.labels(kind=safe_kind, profile=safe_profile).inc()

    def pii_detection_count(self, kind: str, profile: str) -> int:
        with self._lock:
            return self._pii_detections[(kind, profile)]

    def record_constitution_violation(self, *, principle: str, source: str) -> None:
        """Count a violated constitution article (020, 040).

        ``source`` separates a code-proven violation from a judged one: they need
        different responses — a regex failure is a bug, a judge finding is a review.
        """
        safe_principle = (principle or "unknown").strip()[:64] or "unknown"
        safe_source = (source or "unknown").strip()[:32] or "unknown"
        with self._lock:
            self._constitution_violations[(safe_principle, safe_source)] += 1
        _palatium_constitution_violation_total.labels(principle=safe_principle, source=safe_source).inc()

    def constitution_violation_count(self, principle: str, source: str) -> int:
        with self._lock:
            return self._constitution_violations[(principle, source)]

    def record_attachment_parse(self, *, extraction_source: str, media_kind: str) -> None:
        """Count a successful parse by provenance (closed label vocabularies)."""
        safe_source = (extraction_source or "none").strip()[:32] or "none"
        safe_kind = (media_kind or "other").strip()[:32] or "other"
        with self._lock:
            self._attachment_parses[(safe_source, safe_kind)] += 1
        _palatium_attachment_parse_total.labels(
            extraction_source=safe_source,
            media_kind=safe_kind,
        ).inc()

    def attachment_parse_count(self, extraction_source: str, media_kind: str) -> int:
        with self._lock:
            return self._attachment_parses[(extraction_source, media_kind)]

    def record_input_screen(self, *, outcome: str, category: str) -> None:
        """Count a semantic input-screen verdict (P3, 040).

        ``outcome`` is one of ``clean``/``flagged``/``error``; ``category`` comes
        from the closed :data:`ScreenCategory` vocabulary. Neither label can carry
        document text, so the series stays finite and leak-free.
        """
        safe_outcome = (outcome or "error").strip()[:16] or "error"
        safe_category = (category or "none").strip()[:32] or "none"
        with self._lock:
            self._input_screens[(safe_outcome, safe_category)] += 1
        _palatium_input_screen_total.labels(outcome=safe_outcome, category=safe_category).inc()

    def input_screen_count(self, outcome: str, category: str) -> int:
        with self._lock:
            return self._input_screens[(outcome, category)]

    def record_attachment_read(
        self,
        *,
        kind: str,
        ocr_applied: bool,
        ocr_engine: str,
        ocr_cached: bool,
    ) -> None:
        """Count ``platform.read_attachment`` outcomes (closed label sets, 040)."""
        safe_kind = (kind or "unknown").strip()[:32] or "unknown"
        applied = "true" if ocr_applied else "false"
        safe_engine = (ocr_engine or "none").strip()[:32] or "none"
        cached = "true" if ocr_cached else "false"
        with self._lock:
            self._attachment_reads[(safe_kind, applied, safe_engine, cached)] += 1
        _palatium_attachment_read_total.labels(
            kind=safe_kind,
            ocr_applied=applied,
            ocr_engine=safe_engine,
            ocr_cached=cached,
        ).inc()

    def attachment_read_count(
        self,
        *,
        kind: str,
        ocr_applied: bool,
        ocr_engine: str,
        ocr_cached: bool,
    ) -> int:
        applied = "true" if ocr_applied else "false"
        cached = "true" if ocr_cached else "false"
        with self._lock:
            return self._attachment_reads[(kind, applied, ocr_engine, cached)]

    def record_vision_image(self, *, outcome: str, reason: str) -> None:
        """Count one chat image part by admission outcome (ADR 0007, closed labels)."""
        safe_outcome = (outcome or "unknown").strip()[:16] or "unknown"
        safe_reason = (reason or "none").strip()[:32] or "none"
        with self._lock:
            self._vision_images[(safe_outcome, safe_reason)] += 1
        _palatium_vision_image_total.labels(outcome=safe_outcome, reason=safe_reason).inc()

    def vision_image_count(self, *, outcome: str, reason: str) -> int:
        with self._lock:
            return self._vision_images[(outcome, reason)]

    def record_memory_query_duration(self, duration_seconds: float) -> None:
        _palatium_memory_query_duration_seconds.observe(max(0.0, duration_seconds))

    def record_memory_entry_size(self, *, memory_type: str, size_bytes: int) -> None:
        safe_type = (memory_type or "unknown").strip()[:32] or "unknown"
        _palatium_memory_entry_size_bytes.labels(memory_type=safe_type).observe(max(0, size_bytes))

    def record_memory_embedding_failed(self, *, stage: str, error_type: str) -> None:
        """Count a degraded embedding step: the write landed, recall is textual only.

        A failed embed on ``put`` is **not** a failed write — the row is stored with
        ``embedding = NULL`` and ``_search_fts`` still finds it. That is exactly why the
        event needs a series: the user-visible turn is unchanged, so without this counter
        a dead provider silently drops every row out of vector recall.

        Both labels are closed sets: ``stage`` is the write path (a new stage is an edit
        here, not a string at a call site) and ``error_type`` is the ``ErrorCode``
        vocabulary, which classifies by exception *type*. The provider's message never
        reaches a label — it can carry a key or a user quote, and this endpoint is scraped.
        """
        stage_label = stage if stage in _MEMORY_EMBED_FAIL_STAGES else "other"
        type_label = error_type if error_type in _MEMORY_EMBED_FAIL_TYPES else "unknown"
        with self._lock:
            self._memory_embedding_failed[(stage_label, type_label)] += 1
        _palatium_memory_embedding_failed_total.labels(stage=stage_label, error_type=type_label).inc()

    def memory_embedding_failed_count(self, *, stage: str, error_type: str) -> int:
        """In-process count for the same closed labels (tests and CLI reports)."""
        stage_label = stage if stage in _MEMORY_EMBED_FAIL_STAGES else "other"
        type_label = error_type if error_type in _MEMORY_EMBED_FAIL_TYPES else "unknown"
        with self._lock:
            return self._memory_embedding_failed.get((stage_label, type_label), 0)

    def record_memory_graph_fallback(self, *, reason: str) -> None:
        """Count one *degradation* of the graph tier (not a chosen in-memory backend).

        ``GRAPH_QUERY_BACKEND=neo4j`` with an empty ``GRAPHITI_NEO4J_PASSWORD`` builds the
        in-memory ports: the API still answers, recall just loses the long-term tier. Before
        this series that only produced a boot-time ``logger.warning``, which nobody reads
        after a deploy — the counter is the durable signal, and ``reason`` says which fix
        the operator owes (secret / driver / config / retention).

        Deliberately **not** called for ``backend=in_memory``: that is a configuration, not
        a degradation, and counting it would make the alert fire on every dev install.
        """
        label = reason if reason in _MEMORY_GRAPH_FALLBACK_REASONS else "other"
        with self._lock:
            self._memory_graph_fallback[label] += 1
        _palatium_memory_graph_fallback_total.labels(reason=label).inc()

    def memory_graph_fallback_count(self, reason: str) -> int:
        """In-process count of degraded graph builds by closed reason."""
        label = reason if reason in _MEMORY_GRAPH_FALLBACK_REASONS else "other"
        with self._lock:
            return self._memory_graph_fallback.get(label, 0)

    def record_memory_graph_backend(self, *, configured: str, effective: str) -> None:
        """Publish the built backend pair (1 = current), sanitized to the closed vocabulary.

        A pair, not a single value: ``{configured="neo4j",effective="in_memory"}`` is an
        incident and ``{configured="in_memory",effective="in_memory"}`` is a dev box. One
        gauge without both labels cannot tell them apart.

        The previous pair is set back to 0 rather than left at 1. ``prometheus_client`` keeps
        every label combination it has ever seen, so a process that built the ports twice
        (bootstrap, then a test harness or a reconfigure) would otherwise leave two series
        at 1 — and an alert written as ``== 1`` would page on the *old* pair forever.
        """
        configured_label = configured if configured in _MEMORY_GRAPH_BACKENDS else "unknown"
        effective_label = effective if effective in _MEMORY_GRAPH_BACKENDS else "unknown"
        pair = (configured_label, effective_label)
        with self._lock:
            previous = self._memory_graph_backend
            self._memory_graph_backend = pair
        if previous is not None and previous != pair:
            _palatium_memory_graph_backend.labels(configured=previous[0], effective=previous[1]).set(0)
        _palatium_memory_graph_backend.labels(configured=configured_label, effective=effective_label).set(1)

    def memory_graph_backend(self) -> tuple[str, str] | None:
        """Last published ``(configured, effective)`` pair, or ``None`` before any build."""
        with self._lock:
            return self._memory_graph_backend

    def record_memory_extract_queue(self, *, depth: int, lag_seconds: float, dead: int = 0) -> None:
        """Publish durable extract queue depth / lag / DLQ size (Wave M3)."""
        _palatium_memory_extract_queue_depth.set(max(0, int(depth)))
        _palatium_memory_extract_queue_lag_seconds.set(max(0.0, float(lag_seconds)))
        _palatium_memory_extract_dead_letter_total.set(max(0, int(dead)))

    def record_memory_extract_enqueue_refused(self, *, reason: str) -> None:
        """Count a refused enqueue by ceiling: ``queue_full`` (global) or ``tenant_full`` (M3 E7)."""
        safe_reason = (reason or "unknown").strip()[:32] or "unknown"
        with self._lock:
            self._extract_refusals[safe_reason] += 1
        _palatium_memory_extract_enqueue_refused_total.labels(reason=safe_reason).inc()

    def memory_extract_enqueue_refused_count(self, reason: str) -> int:
        with self._lock:
            return self._extract_refusals[reason]

    def record_memory_extract_skipped(self, *, reason: str) -> None:
        """Count turns whose extract was skipped by policy, not by capacity (060)."""
        safe_reason = (reason or "unknown").strip()[:64] or "unknown"
        with self._lock:
            self._extract_skips[safe_reason] += 1
        _palatium_memory_extract_skipped_total.labels(reason=safe_reason).inc()

    def memory_extract_skipped_count(self, reason: str) -> int:
        with self._lock:
            return self._extract_skips[reason]

    def record_memory_extract_fact_dropped(self, *, reason: str) -> None:
        """Count one candidate refused by the extract evidence/PII/scope gate (S-06).

        The reason is a closed set owned by ``memory_keeper.parsing``; anything else is
        counted as ``unknown`` so a caller typo cannot open a new Prometheus series (040).
        """
        safe_reason = reason if reason in _MEMORY_FACT_DROP_REASONS else "unknown"
        with self._lock:
            self._extract_fact_drops[safe_reason] += 1
        _palatium_memory_extract_fact_dropped_total.labels(reason=safe_reason).inc()

    def memory_extract_fact_dropped_count(self, reason: str) -> int:
        with self._lock:
            return self._extract_fact_drops[reason]

    def record_memory_recall_at_k(self, *, k: int, value: float) -> None:
        """Publish offline-eval Recall@k (0..1). Runtime traffic must not call this."""
        safe_k = str(max(1, min(int(k), 50)))
        clamped = max(0.0, min(1.0, float(value)))
        _palatium_memory_recall_at_k.labels(k=safe_k).set(clamped)

    def record_memory_promote_error(self, *, error_type: str = "runtime") -> None:
        """Count a promote-batch failure (job / GraphWritePort)."""
        safe = (error_type or "runtime").strip()[:64] or "runtime"
        _palatium_memory_promote_errors_total.labels(error_type=safe).inc()

    def record_memory_promote_blocked_pii(self, *, count: int = 1) -> None:
        """Count PII supersedes withheld for a human decision (M5 audit F3)."""
        _palatium_memory_promote_blocked_pii_total.inc(max(1, int(count)))

    def record_memory_recall_source(self, *, source: str) -> None:
        """Count hot-path Select by source (scratchpad/medium/graph/skipped_*)."""
        safe = (source or "unknown").strip()[:64] or "unknown"
        _palatium_memory_recall_source_total.labels(source=safe).inc()

    def record_memory_notes_block(self, *, outcome: str) -> None:
        """Count the ``RECENT NOTES`` channel by outcome (D4b-3).

        Four closed outcomes, because "nothing was delivered" has two different causes
        and one of them is not a loss at all:

        * ``delivered`` — every standing pin reached the prompt (the denominator);
        * ``delivered_partial`` — some pins did, and at least one was withheld by the I4
          marker guard: a mixed batch hides a lost instruction behind a rendered block;
        * ``dropped_marker`` — the I4 marker guard withheld the pin. That *is* a lost
          instruction, and it used to be invisible in every log;
        * ``dropped_blank`` — the pin was whitespace; nothing was lost, and folding it
          into ``dropped_marker`` would dress a no-op up as an incident.

        A turn with no pins calls nothing: a drop label must not be a synonym for
        "ordinary turn", or the ratio would be unreadable.
        """
        safe_outcome = outcome if outcome in _NOTES_BLOCK_OUTCOMES else "unknown"
        with self._lock:
            self._notes_block_outcomes[safe_outcome] += 1
        _palatium_memory_notes_block_total.labels(outcome=safe_outcome).inc()

    def memory_notes_block_count(self, outcome: str) -> int:
        with self._lock:
            return self._notes_block_outcomes[outcome]

    def record_memory_trust_upgrade(self, *, reason: str) -> None:
        """Count inferred→verified upgrades (ADR 0008 corroboration / CMD3 verify)."""
        safe = (reason or "unknown").strip()[:64] or "unknown"
        _palatium_memory_trust_upgrade_total.labels(reason=safe).inc()

    def record_memory_origin_ceiling(self, *, action: str) -> None:
        """Count ceiling actions: demoted | excluded | promote_blocked."""
        safe = (action or "unknown").strip()[:64] or "unknown"
        _palatium_memory_origin_ceiling_total.labels(action=safe).inc()

    def record_prompt_cache_hint(self, *, tier: str) -> None:
        """Count prompt-cache hints by assembly tier (stable|context|volatile|skipped)."""
        safe = (tier or "unknown").strip()[:32] or "unknown"
        _palatium_prompt_cache_hint_total.labels(tier=safe).inc()

    def record_prompt_cache_tokens(self, *, cache_read_tokens: int, cache_write_tokens: int) -> None:
        """Provider-reported prompt-cache tokens (read=hit, write=create); zeroes skipped."""
        if cache_read_tokens > 0:
            _palatium_prompt_cache_tokens_total.labels(direction="read").inc(cache_read_tokens)
        if cache_write_tokens > 0:
            _palatium_prompt_cache_tokens_total.labels(direction="write").inc(cache_write_tokens)

    def record_attachment_sticky(self, *, action: str) -> None:
        """Count sticky attachment policy actions (SB0/SB1)."""
        safe = (action or "unknown").strip()[:64] or "unknown"
        _palatium_attachment_sticky_total.labels(action=safe).inc()

    def record_turn_duration(
        self,
        *,
        task_kind: str,
        strategy: str,
        duration_seconds: float,
    ) -> None:
        kind = (task_kind or "unknown").strip()[:64] or "unknown"
        strat = (strategy or "unknown").strip()[:64] or "unknown"
        _palatium_turn_duration_seconds.labels(task_kind=kind, strategy=strat).observe(max(0.0, float(duration_seconds)))

    def record_llm_ttft(self, duration_seconds: float) -> None:
        _palatium_llm_ttft_seconds.observe(max(0.0, float(duration_seconds)))

    def record_sse_ttft(self, duration_seconds: float) -> None:
        """First answer_delta after process_stream bind (user-visible TTFT)."""
        _palatium_sse_ttft_seconds.observe(max(0.0, float(duration_seconds)))

    def record_sse_first_block(self, duration_seconds: float) -> None:
        """First typed ``block_delta``: the structured preview's real start."""
        _palatium_sse_first_block_seconds.observe(max(0.0, float(duration_seconds)))

    def record_sse_layout_shift(self, *, contract: str) -> None:
        """Count a frame that overwrites content already shown to the user.

        A ``replace`` frame is correct only for the deprecated
        ``legacy_markdown`` migration contract (dual-emit). Under the
        structured contract this must stay at zero; a non-zero rate is an alert,
        not a metric to watch (040).
        """
        safe = (contract or "unknown").strip()[:32] or "unknown"
        _palatium_sse_layout_shift_total.labels(contract=safe).inc()

    def record_sse_answer_mismatch(self, *, surface: str) -> None:
        """Count a turn whose final text was not the text the preview painted.

        The user watched one answer and ended with another — the ``title_on_utterance``
        → template swap (live 2026-11-30). Not a repaint frame (that is layout shift):
        here the final body itself disagrees with the preview. Alert on any increase.
        """
        safe = (surface or "unknown").strip()[:32] or "unknown"
        _palatium_sse_answer_mismatch_total.labels(surface=safe).inc()
        with self._lock:
            self._answer_mismatches[safe] += 1

    def sse_answer_mismatch_count(self, surface: str) -> int:
        with self._lock:
            return self._answer_mismatches[(surface or "unknown").strip()[:32] or "unknown"]

    def record_writer_tier_noop(self, *, reason: str) -> None:
        """Count a no-op selective-mid enablement (same upstream for small and mid)."""
        safe = (reason or "unknown").strip()[:64] or "unknown"
        _palatium_writer_tier_noop_total.labels(reason=safe).inc()
        with self._lock:
            self._writer_tier_noops[safe] += 1

    def writer_tier_noop_count(self, reason: str) -> int:
        with self._lock:
            return self._writer_tier_noops[(reason or "unknown").strip()[:64] or "unknown"]

    def record_utf8_decode_failure(self, *, kind: str) -> None:
        """Bytes were replaced by U+FFFD: extracted text is lossy for this upload.

        Silent ``errors="replace"`` masks a real defect (mojibake, truncated OCR,
        wrong encoding guess); the counter makes it visible in dashboards (040).
        """
        safe = (kind or "unknown").strip()[:32] or "unknown"
        _palatium_utf8_decode_failures_total.labels(kind=safe).inc()

    def record_code_execute_outcome(self, outcome: str) -> None:
        """Closed-set sandbox outcome (ADR 0029); never pass code/user labels."""
        from palatium_ai.domain.code_execute.types import CODE_EXECUTE_OUTCOMES

        safe = outcome.strip() if outcome.strip() in CODE_EXECUTE_OUTCOMES else "error"
        _palatium_code_execute_outcome_total.labels(outcome=safe).inc()

    def observe_code_execute_duration_ms(self, duration_ms: int) -> None:
        _palatium_code_execute_duration_seconds.observe(max(0.0, float(duration_ms) / 1000.0))

    def record_cache_hit(self, *, cache_layer: str) -> None:
        layer = (cache_layer or "unknown").strip()[:32] or "unknown"
        _palatium_cache_hit_total.labels(cache_layer=layer).inc()

    def record_cache_miss(self, *, cache_layer: str) -> None:
        layer = (cache_layer or "unknown").strip()[:32] or "unknown"
        _palatium_cache_miss_total.labels(cache_layer=layer).inc()

    def node_execution_count(self, agent_type: str, node_name: str) -> int:
        with self._lock:
            return self._node_executions[(agent_type, node_name)]

    def error_count(self, agent_type: str, error_type: str) -> int:
        with self._lock:
            return self._errors[(agent_type, error_type)]

    def escalation_count(self, reason: str) -> int:
        with self._lock:
            return self._escalations[reason]

    def context_tokens_count(self, agent_type: str) -> int:
        with self._lock:
            return self._context_tokens[agent_type]


agent_metrics = AgentMetrics()


def warm_intent_observability() -> None:
    """D9-2 zero-initialisation, callable once per boot (``create_app``).

    A thin wrapper so the presentation layer does not reach into ``agent_metrics`` internals
    and so the name reads as an action at the call site (T-D9e).
    """
    agent_metrics.warm_intent_observability()
