# src/palatium_ai/application/agents/harness.py

"""Harness — execute_with_guardrails (065)."""

from __future__ import annotations

import asyncio
import inspect

from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING

from palatium_ai.application.agents.llm_concurrency import acquire_llm_slot
from palatium_ai.application.services.context_builder import ContextBuilder
from palatium_ai.application.services.cost_budget import CostBudgetExceededError
from palatium_ai.application.services.turn_budget_guard import pre_send_gate
from palatium_ai.core.config import get_settings
from palatium_ai.core.context.tokens import count_tokens
from palatium_ai.core.exceptions import AgentExecutionError
from palatium_ai.core.logging import get_logger
from palatium_ai.core.logging.context import org_id_var, user_id_var
from palatium_ai.core.observability.gen_ai import chat_span, provider_name_from_model
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.observability.redaction import hash8
from palatium_ai.core.observability.tracing import add_gen_ai_attributes, traceable
from palatium_ai.core.observability.turn_tokens import get_turn_token_collector
from palatium_ai.core.resilience import CircuitOpenError
from palatium_ai.core.resilience.retry import retry_async
from palatium_ai.core.security.secret_scanner import (
    redact_text,
    secret_pattern_labels,
)
from palatium_ai.domain.agents.base import BaseAgent
from palatium_ai.domain.agents.messages import AGENT_TIMEOUT_MARKER, AgentInput, AgentOutput
from palatium_ai.domain.agents.output_contracts import check_agent_output_schema
from palatium_ai.domain.content.citations import CitationRef
from palatium_ai.domain.llm.controls import ReasoningEffort, TextVerbosity
from palatium_ai.domain.llm.errors import EmptyLLMCompletionError, LLMRefusalError, StructuredOutputUnsupportedError
from palatium_ai.domain.llm.models import (
    ChatMessage,
    LLMCompletion,
    LLMResponseFormat,
    LLMStreamDelta,
    LLMUsage,
    completion_outcome,
)
from palatium_ai.domain.llm.structured_output import assert_json_schema_request
from palatium_ai.domain.memory.compact import CompactRequest
from palatium_ai.domain.policies.llm_retry import (
    default_llm_retry_policy,
    is_transient_llm_error,
    shared_backoff_seconds,
)
from palatium_ai.domain.policies.llm_timeout import compute_llm_timeout_seconds
from palatium_ai.domain.policies.prompt_assembly import PromptAssemblyPolicy
from palatium_ai.domain.policies.reasoning_effort import ReasoningEffortPolicy
from palatium_ai.domain.policies.subagent_context import (
    assert_fresh_handoff_context,
    context_char_len,
    context_ratio,
)
from palatium_ai.domain.policies.turn_budget import BudgetExhaustedError
from palatium_ai.domain.policies.types import AgentRole

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

    from pydantic import BaseModel

    from palatium_ai.application.services.cost_budget import CostBudgetService
    from palatium_ai.core.observability.cost_tracker import CostTracker
    from palatium_ai.domain.agents.agent_config import AgentConfig
    from palatium_ai.domain.ports.llm import LlmCostEstimatorPort, LLMPort
    from palatium_ai.infrastructure.llm.factory import LLMClientFactory

DeltaCallback = Callable[[str], object]

logger = get_logger(__name__)

_DEFAULT_MAX_TOKENS = 2048
_PROMPT_ARCHIVE_MAX_CHARS = 4_000


def _maybe_archive_prompts(*, agent_role: str, messages: list[ChatMessage]) -> None:
    """Opt-in redacted prompt archive for debug threads (dev-only setting, 020).

    When ``LLM_PROMPT_ARCHIVE_ENABLED=False`` (prod default) this returns before any
    redaction/join work and never emits ``harness.llm_prompt_archive`` — no prompt
    body reaches Sentry/OTel via this path. No archive-only heavy imports.
    """
    try:
        settings = get_settings()
    except Exception:  # noqa: BLE001  # settings may be unavailable in unit stubs
        return
    if not settings.observability.llm_prompt_archive_enabled:
        return
    if settings.app.environment != "development":
        return
    parts: list[str] = []
    for message in messages:
        redacted = redact_text(message.content or "")
        parts.append(f"{message.role}:{redacted}")
    joined = "\n".join(parts)
    logger.info(
        "harness.llm_prompt_archive",
        agent_role=agent_role,
        prompt_hash=hash8(joined),
        prompt_chars=len(joined),
        prompt_preview=joined[:_PROMPT_ARCHIVE_MAX_CHARS],
    )


def _prompt_token_estimate(messages: list[ChatMessage]) -> int:
    """JIT token estimate for dynamic timeout (065 tokenizer helper)."""
    return sum(count_tokens(message.content) for message in messages)


def _resolve_call_timeout_seconds(
    config: AgentConfig,
    messages: list[ChatMessage],
    *,
    max_tokens: int | None,
) -> float:
    """Dynamic provider timeout capped by agent budget (Phase 4) and per-call ceiling."""
    dynamic = compute_llm_timeout_seconds(
        prompt_tokens=_prompt_token_estimate(messages),
        max_tokens=max_tokens if max_tokens is not None else _DEFAULT_MAX_TOKENS,
    )
    resolved = min(dynamic, float(config.timeout_seconds))
    if config.llm_call_timeout_seconds is not None:
        # A retry loop multiplies this bound: without the ceiling, a classification
        # call could sit on the provider until the whole-agent budget expires.
        resolved = min(resolved, float(config.llm_call_timeout_seconds))
    return resolved


def _record_prompt_assembly_tiers(messages: list[ChatMessage]) -> None:
    """Count which PromptAssembly system tiers actually hit the provider (CMD2)."""
    recorded = False
    for message in messages:
        if message.role != "system":
            continue
        content = (message.content or "").lstrip()
        if content.startswith("## Stable"):
            agent_metrics.record_prompt_cache_hint(tier="stable")
            recorded = True
        elif content.startswith("## Context"):
            agent_metrics.record_prompt_cache_hint(tier="context")
            recorded = True
        elif content.startswith("## Volatile"):
            agent_metrics.record_prompt_cache_hint(tier="volatile")
            recorded = True
    if not recorded and messages and messages[0].role == "system" and messages[0].cache_control == "ephemeral":
        # Legacy single system prompt (no assemble headers) still counts as stable.
        agent_metrics.record_prompt_cache_hint(tier="stable")


def _with_system_prompt_cache(messages: list[ChatMessage]) -> list[ChatMessage]:
    """Mark the leading stable system message for provider prompt/prefix cache (CMD2)."""
    cached = PromptAssemblyPolicy.apply_cache_hints(messages)
    _record_prompt_assembly_tiers(cached)
    return cached


async def _accumulate_stream_deltas(
    deltas: AsyncIterator[LLMStreamDelta],
    *,
    on_delta: DeltaCallback | None,
    initial_model: str,
) -> LLMCompletion:
    """Join stream chunks into one completion; optionally forward content deltas."""
    pieces: list[str] = []
    finish_reason: str | None = None
    usage = LLMUsage()
    cost_usd: float | None = None
    model = initial_model
    citations: list[CitationRef] = []
    async for delta in deltas:
        if delta.content:
            pieces.append(delta.content)
            if on_delta is not None:
                maybe = on_delta(delta.content)
                if inspect.isawaitable(maybe):
                    await maybe
        if delta.finish_reason:
            finish_reason = delta.finish_reason
        if delta.usage is not None:
            usage = delta.usage
        if delta.cost_usd is not None:
            cost_usd = delta.cost_usd
        if delta.model:
            model = delta.model
        if delta.citations:
            citations.extend(delta.citations)
    return LLMCompletion(
        content="".join(pieces),
        model=model,
        usage=usage,
        finish_reason=finish_reason,
        cost_usd=cost_usd,
        citations=tuple(citations),
    )


def _log_completion_outcome(
    *,
    config: AgentConfig,
    completion: LLMCompletion,
    attempt: int,
    max_tokens: int | None,
    response_format: LLMResponseFormat | None,
) -> None:
    """One line per completed LLM call: why generation stopped (ADR-0015).

    ``finish_reason`` was absent from every log, so a ``length`` stop was indistinguishable
    from a malformed JSON answer and the 2026-11-20 truncation read as ``invalid_json``.
    A truncated or refused call is logged at ``warning``; everything else at ``debug``
    (the same level as ``harness.llm_call``), so the shape of the answer is visible
    without new noise.
    """
    outcome = completion_outcome(completion.finish_reason)
    agent_metrics.record_llm_completion_outcome(outcome=outcome)
    payload = {
        "agent": config.name,
        "agent_role": config.role,
        "model": completion.model or "unknown",
        "attempt": attempt,
        "max_retries": config.max_retries,
        "response_format": response_format or "text",
        "max_tokens": max_tokens,
        "finish_reason": completion.finish_reason or "unknown",
        "outcome": outcome,
        "completion_tokens": completion.usage.completion_tokens,
        "content_chars": len(completion.content),
        "truncated": outcome == "incomplete",
        "refused": outcome == "refusal",
    }
    if outcome == "complete":
        logger.debug("harness.llm_result", **payload)
    else:
        logger.warning("harness.llm_result", **payload)


def _resolve_cost_usd(
    *,
    completion: LLMCompletion,
    fallback_model: str,
    estimator: LlmCostEstimatorPort | None,
) -> float:
    """Prefer the provider/gateway-reported cost; fall back to the local price table (040).

    A gateway resolving opaque tier aliases (``tier-small`` → real model) is the only
    component that can price the call, so its reported cost is authoritative. The local
    estimator cannot resolve an alias at all and raised on every call, which left
    ``palatium_agent_cost_usd_total`` permanently at zero.
    """
    if completion.cost_usd is not None:
        return completion.cost_usd
    if estimator is None:
        return 0.0
    return estimator(
        model=completion.model or fallback_model,
        prompt_tokens=completion.usage.prompt_tokens,
        completion_tokens=completion.usage.completion_tokens,
    )


def _missing_cost_reason(*, model: str) -> str:
    """Closed reason set for ``palatium_llm_cost_missing_total`` (040 cardinality)."""
    if model.strip().lower().startswith("tier-"):
        return "tier_alias"
    return "unpriced_model"


def _record_missing_cost_if_needed(
    *,
    completion: LLMCompletion,
    cost_usd: float,
    fallback_model: str,
    agent_role: str,
) -> None:
    """Emit metric+log when tokens exist but USD is unresolved (gateway gap)."""
    usage = completion.usage
    if completion.cost_usd is not None:
        return
    if cost_usd > 0.0:
        return
    if usage.prompt_tokens <= 0 and usage.completion_tokens <= 0:
        return
    model = (completion.model or fallback_model or "unknown").strip() or "unknown"
    reason = _missing_cost_reason(model=model)
    agent_metrics.record_llm_cost_missing(reason=reason)
    logger.debug(
        "llm.cost.missing",
        agent_role=agent_role,
        model=model,
        reason=reason,
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
    )


def _redact_secret_fields(value: str, *, agent_type: str, stage: str) -> str:
    """Mask secret-shaped substrings, recording a metric when anything matched (020, 040)."""
    labels = secret_pattern_labels(value)
    if not labels:
        return value
    agent_metrics.record_secret_redaction(agent_type=agent_type, stage=stage)
    logger.warning(
        "harness.secret_redacted",
        agent=agent_type,
        stage=stage,
        rules=list(labels),
    )
    return redact_text(value)


class Harness:
    """Guardrails entry point for graph nodes (HarnessPort implementation)."""

    def __init__(
        self,
        *,
        context_builder: ContextBuilder | None = None,
        llm_factory: LLMClientFactory | None = None,
        llm: LLMPort | None = None,
        cost_budget: CostBudgetService | None = None,
        cost_estimator: LlmCostEstimatorPort | None = None,
        cost_tracker: CostTracker | None = None,
    ) -> None:
        self._context_builder = context_builder or ContextBuilder()
        self._llm_factory = llm_factory
        self._llm = llm
        self._cost_budget = cost_budget
        self._cost_estimator = cost_estimator
        self._cost_tracker = cost_tracker

    def _resolve_llm(self, config: AgentConfig) -> LLMPort:
        if self._llm is not None:
            return self._llm
        if self._llm_factory is not None:
            return self._llm_factory.get_client_for_agent(config)
        msg = "Harness has no LLM configured (llm or llm_factory required)"
        raise RuntimeError(msg)

    def _record_llm_usage(
        self,
        *,
        config: AgentConfig,
        completion: LLMCompletion,
        fallback_model: str,
    ) -> float:
        usage = completion.usage
        cost_usd = _resolve_cost_usd(
            completion=completion,
            fallback_model=fallback_model,
            estimator=self._cost_estimator,
        )
        _record_missing_cost_if_needed(
            completion=completion,
            cost_usd=cost_usd,
            fallback_model=fallback_model,
            agent_role=config.role,
        )
        agent_metrics.record_token_usage(
            agent_type=config.role,
            agent_name=config.name,
            model=completion.model,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            cost_usd=cost_usd,
        )
        agent_metrics.record_prompt_cache_tokens(
            cache_read_tokens=usage.cache_read_tokens,
            cache_write_tokens=usage.cache_write_tokens,
        )
        turn_tokens = get_turn_token_collector()
        if turn_tokens is not None:
            turn_tokens.record(
                agent=config.name,
                model=completion.model,
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
                cost_usd=cost_usd,
            )
        self._stamp_gen_ai_span(
            completion=completion,
            fallback_model=fallback_model,
            cost_usd=cost_usd,
        )
        return cost_usd

    def _stamp_gen_ai_span(
        self,
        *,
        completion: LLMCompletion,
        fallback_model: str,
        cost_usd: float,
    ) -> None:
        try:
            from opentelemetry import trace
        except ImportError:  # pragma: no cover
            return
        span = trace.get_current_span()
        if span is None or not span.is_recording():
            return
        model = (completion.model or fallback_model or "unknown").strip() or "unknown"
        add_gen_ai_attributes(
            span,
            model=model,
            usage=completion.usage,
            cost_usd=cost_usd,
            finish_reason=completion.finish_reason,
        )

    async def _track_cost_if_needed(
        self,
        *,
        config: AgentConfig,
        completion: LLMCompletion,
        cost_usd: float,
    ) -> None:
        """One record per completed call, price known or not (C6).

        A zero here is a *known* zero (the provider reported it, or no price was resolvable),
        not an absent call: skipping the record made the attempt/cost counters disagree per
        agent, and the reconciliation table read "no completion" where there was one.
        ``CostTracker.record`` still writes nothing to the daily aggregate for zero.
        """
        if self._cost_tracker is None:
            return
        await self._cost_tracker.record(
            org_id=(org_id_var.get() or "").strip() or "default",
            user_id=(user_id_var.get() or "").strip() or "anonymous",
            agent_role=config.role,
            model=completion.model or "unknown",
            cost_usd=cost_usd,
        )

    async def _settle_refusal(
        self,
        *,
        config: AgentConfig,
        completion: LLMCompletion,
        fallback_model: str,
    ) -> None:
        """Turn a policy refusal into a typed, non-retryable failure (C25).

        Checked on ``finish_reason`` **before** any parse: a refusal body is model prose,
        so a caller that parsed it would either publish it as the answer or feed it to the
        schema repair loop, which buys the same refusal again. Accounting comes first —
        the tokens were paid for, and a refusal that skipped cost recording would let
        exactly the unusable calls escape the turn budget.
        """
        if completion_outcome(completion.finish_reason) != "refusal":
            return
        cost_usd = self._record_llm_usage(
            config=config,
            completion=completion,
            fallback_model=fallback_model,
        )
        await self._track_cost_if_needed(config=config, completion=completion, cost_usd=cost_usd)
        agent_metrics.record_error(config.role, "llm_refusal")
        raise LLMRefusalError(
            finish_reason=completion.finish_reason,
            model=completion.model or fallback_model,
        )

    async def _llm_generate_once(
        self,
        *,
        llm: LLMPort,
        config: AgentConfig,
        messages: list[ChatMessage],
        resolved_model: str | None,
        response_format: LLMResponseFormat | None,
        response_model: type[BaseModel] | None,
        response_schema: Mapping[str, Any] | None,
        max_tokens: int | None,
        attempt: int,
        prompt_version: str,
        reasoning_effort: ReasoningEffort | None,
        verbosity: TextVerbosity | None,
    ) -> LLMCompletion:
        """One LLM attempt — empty completion raises into the retry loop (W8.3)."""
        logger.debug(
            "harness.llm_call",
            agent=config.name,
            agent_role=config.role,
            model=_logged_model(config, llm),
            attempt=attempt,
            max_retries=config.max_retries,
            response_format=response_format or "text",
            prompt_version=prompt_version,
            # "requested", not applied (C5): this line is written before the request exists,
            # and the adapter may still drop the axis. Applied truth lives in
            # ``llm.params.negotiated`` (requested_params + applied_params).
            requested_reasoning_effort=reasoning_effort,
            requested_verbosity=verbosity,
        )
        if self._cost_budget is not None:
            self._cost_budget.assert_turn_allows_call()
        # SPEC-007 §3: the turn's own ceiling is asked *before* the attempt is counted, so a
        # request that was never sent cannot appear in ``llm_calls``. The returned cap is
        # ``None`` unless the guard is in ``enforce`` — shadow must not change behaviour.
        budget_timeout_cap = pre_send_gate()
        _note_model_request()
        cached_messages = _with_system_prompt_cache(messages)
        _maybe_archive_prompts(agent_role=config.role, messages=cached_messages)
        call_timeout = _resolve_call_timeout_seconds(config, cached_messages, max_tokens=max_tokens)
        if budget_timeout_cap is not None:
            # One request may not cross the wall by itself: the provider timeout is the
            # smaller of the per-call ceiling and what the turn has left (SPEC-007 §3 п.3).
            call_timeout = min(call_timeout, budget_timeout_cap)
        requested_model = _logged_model(config, llm)
        # SPEC-006 §5: the chat span sits on the call itself, so usage and finish reason
        # are written from the response — never reconstructed after the turn (040).
        with chat_span(
            model=requested_model,
            provider=provider_name_from_model(requested_model),
            agent_role=config.role,
            prompt_version=prompt_version,
            temperature=config.temperature,
        ) as chat:
            async with acquire_llm_slot():
                completion = await asyncio.wait_for(
                    llm.generate(
                        cached_messages,
                        model=resolved_model,
                        temperature=config.temperature,
                        max_tokens=max_tokens,
                        response_format=response_format,
                        response_model=response_model,
                        response_schema=response_schema,
                        timeout_seconds=call_timeout,
                        reasoning_effort=reasoning_effort,
                        verbosity=verbosity,
                    ),
                    timeout=call_timeout,
                )
            chat.record_usage(
                prompt_tokens=completion.usage.prompt_tokens,
                completion_tokens=completion.usage.completion_tokens,
                finish_reason=completion.finish_reason,
            )
            chat.record_content(
                request_messages=[{"role": message.role, "content": message.content} for message in cached_messages],
                response_text=completion.content,
            )
        _log_completion_outcome(
            config=config,
            completion=completion,
            attempt=attempt,
            max_tokens=max_tokens,
            response_format=response_format,
        )
        await self._settle_refusal(
            config=config,
            completion=completion,
            fallback_model=resolved_model or "",
        )
        if not completion.content.strip() and not completion.citations:
            agent_metrics.record_error(config.role, "llm_empty_response")
            logger.warning(
                "llm.empty_response",
                agent=config.name,
                agent_role=config.role,
                model=_logged_model(config, llm),
                attempt=attempt,
                max_retries=config.max_retries,
                response_format=response_format or "text",
                finish_reason=completion.finish_reason,
                prompt_version=prompt_version,
            )
            raise EmptyLLMCompletionError(
                model=completion.model or resolved_model or "",
                finish_reason=completion.finish_reason,
            )
        cost_usd = self._record_llm_usage(
            config=config,
            completion=completion,
            fallback_model=resolved_model or "",
        )
        await self._track_cost_if_needed(config=config, completion=completion, cost_usd=cost_usd)
        return completion

    @traceable(name="harness.call_llm")
    async def call_llm(
        self,
        config: AgentConfig,
        messages: list[ChatMessage],
        *,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        response_schema: Mapping[str, Any] | None = None,
        max_tokens: int | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        verbosity: TextVerbosity | None = None,
    ) -> LLMCompletion:
        """LLM with shared RetryPolicy backoff, budget guard, token metrics (030, W8.3)."""
        assert_json_schema_request(response_format, response_model, response_schema)
        llm = self._resolve_llm(config)
        resolved_model = config.llm_model
        prompt_version = _prompt_version_for_role(config.role)
        effort, verb = _resolve_llm_controls(
            config,
            reasoning_effort=reasoning_effort,
            verbosity=verbosity,
        )
        policy = default_llm_retry_policy(max_attempts=config.max_retries)
        attempt_box = {"n": 0}

        if self._cost_budget is not None:
            self._cost_budget.assert_turn_allows_call()

        async def _once() -> LLMCompletion:
            attempt_box["n"] += 1
            return await self._llm_generate_once(
                llm=llm,
                config=config,
                messages=messages,
                resolved_model=resolved_model,
                response_format=response_format,
                response_model=response_model,
                response_schema=response_schema,
                max_tokens=max_tokens,
                attempt=attempt_box["n"],
                prompt_version=prompt_version,
                reasoning_effort=effort,
                verbosity=verb,
            )

        def _on_retry(state: object) -> None:
            agent_metrics.record_error(config.role, "llm_attempt_failed")
            outcome = getattr(state, "outcome", None)
            error = outcome.exception() if outcome is not None and hasattr(outcome, "exception") else None
            logger.warning(
                "llm.attempt_failed",
                agent=config.name,
                agent_role=config.role,
                model=resolved_model,
                attempt=getattr(state, "attempt_number", attempt_box["n"]),
                max_retries=config.max_retries,
                error_type=type(error).__name__ if error is not None else None,
                retrying=True,
                prompt_version=prompt_version,
            )

        try:
            return await retry_async(
                _once,
                policy=policy,
                is_retryable=_is_retryable_llm_call,
                description=f"llm.{config.role}",
                on_retry=_on_retry,
            )
        except CostBudgetExceededError, StructuredOutputUnsupportedError, LLMRefusalError:
            raise
        except BudgetExhaustedError:
            # SPEC-007: never re-labelled as an LLM failure — the turn is out of calls, and
            # a caller one level up must see that exact fact to pick the terminal writer.
            raise
        except CircuitOpenError as exc:
            raise AgentExecutionError(f"LLM provider circuit open: {exc}") from exc
        except Exception as exc:
            if not isinstance(exc, AgentExecutionError):
                agent_metrics.record_error(config.role, "llm_attempt_failed")
            # `llm.attempt_failed` used to exist only for a *retried* attempt, so a
            # single-attempt agent (intent_classifier) failed with no line at all: the
            # 20.11.2026 cold start left just `duration_ms=10198` and an empty message
            # for ops to guess from. Runbook §3.17b sends a reader to this exact line —
            # it must exist for the attempt that ends the call, with `retrying=False`.
            logger.warning(
                "llm.attempt_failed",
                agent=config.name,
                agent_role=config.role,
                model=resolved_model,
                attempt=attempt_box["n"],
                max_retries=config.max_retries,
                error_type=type(exc).__name__,
                retrying=False,
                prompt_version=prompt_version,
            )
            raise AgentExecutionError(
                f"LLM call failed after {config.max_retries} attempts: {_describe_llm_error(exc)}",
            ) from exc

    async def _stream_once(
        self,
        *,
        llm: LLMPort,
        config: AgentConfig,
        cached_messages: list[ChatMessage],
        resolved_model: str | None,
        response_format: LLMResponseFormat | None,
        response_model: type[BaseModel] | None,
        response_schema: Mapping[str, Any] | None,
        on_delta: DeltaCallback | None,
        max_tokens: int | None,
        call_timeout: float,
        initial_model: str,
        prompt_version: str,
        reasoning_effort: ReasoningEffort | None,
        verbosity: TextVerbosity | None,
        attempt: int,
    ) -> tuple[LLMCompletion, bool]:
        """One stream attempt; returns (completion, forwarded_any_delta)."""
        forwarded = False

        def _guarded_on_delta(chunk: str, *, _cb: DeltaCallback | None = on_delta) -> object:
            nonlocal forwarded
            if chunk:
                forwarded = True
            if _cb is None:
                return None
            return _cb(chunk)

        if self._cost_budget is not None:
            self._cost_budget.assert_turn_allows_call()
        budget_timeout_cap = pre_send_gate()
        if budget_timeout_cap is not None:
            call_timeout = min(call_timeout, budget_timeout_cap)
        _note_model_request()
        with chat_span(
            model=initial_model,
            provider=provider_name_from_model(initial_model),
            agent_role=config.role,
            prompt_version=prompt_version,
            temperature=config.temperature,
        ) as chat:
            async with acquire_llm_slot():
                completion = await asyncio.wait_for(
                    _accumulate_stream_deltas(
                        llm.generate_stream(
                            cached_messages,
                            model=resolved_model,
                            temperature=config.temperature,
                            max_tokens=max_tokens,
                            response_format=response_format,
                            response_model=response_model,
                            response_schema=response_schema,
                            timeout_seconds=call_timeout,
                            reasoning_effort=reasoning_effort,
                            verbosity=verbosity,
                        ),
                        on_delta=_guarded_on_delta,
                        initial_model=initial_model,
                    ),
                    timeout=call_timeout,
                )
            chat.record_usage(
                prompt_tokens=completion.usage.prompt_tokens,
                completion_tokens=completion.usage.completion_tokens,
                finish_reason=completion.finish_reason,
            )
            chat.record_content(
                request_messages=[{"role": message.role, "content": message.content} for message in cached_messages],
                response_text=completion.content,
            )
        # Logged before the empty-answer guard: a stream that stopped on ``length`` and
        # produced nothing is exactly the case whose ``finish_reason`` used to be lost.
        _log_completion_outcome(
            config=config,
            completion=completion,
            attempt=attempt,
            max_tokens=max_tokens,
            response_format=response_format,
        )
        await self._settle_refusal(
            config=config,
            completion=completion,
            fallback_model=resolved_model or "",
        )
        if not completion.content.strip() and not completion.citations:
            agent_metrics.record_error(config.role, "llm_empty_response")
            raise EmptyLLMCompletionError(
                model=completion.model or resolved_model or "",
                finish_reason=completion.finish_reason,
            )
        cost_usd = self._record_llm_usage(
            config=config,
            completion=completion,
            fallback_model=resolved_model or "",
        )
        await self._track_cost_if_needed(
            config=config,
            completion=completion,
            cost_usd=cost_usd,
        )
        return completion, forwarded

    @traceable(name="harness.call_llm_stream")
    async def call_llm_stream(
        self,
        config: AgentConfig,
        messages: list[ChatMessage],
        *,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        response_schema: Mapping[str, Any] | None = None,
        on_delta: DeltaCallback | None = None,
        max_tokens: int | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        verbosity: TextVerbosity | None = None,
    ) -> LLMCompletion:
        """Streaming LLM with retries only before the first delta (no UI duplicates)."""
        assert_json_schema_request(response_format, response_model, response_schema)
        llm = self._resolve_llm(config)
        resolved_model = config.llm_model
        effort, verb = _resolve_llm_controls(
            config,
            reasoning_effort=reasoning_effort,
            verbosity=verbosity,
        )
        if self._cost_budget is not None:
            self._cost_budget.assert_turn_allows_call()

        cached_messages = _with_system_prompt_cache(messages)
        _maybe_archive_prompts(agent_role=config.role, messages=cached_messages)
        call_timeout = _resolve_call_timeout_seconds(config, cached_messages, max_tokens=max_tokens)
        initial_model = _logged_model(config, llm)
        prompt_version = _prompt_version_for_role(config.role)
        policy = default_llm_retry_policy(max_attempts=config.max_retries)
        last_error: Exception | None = None

        for attempt in range(policy.max_attempts):
            forwarded = False
            # SPEC-006 §1: the streaming path must name the model too — the non-stream
            # path logged it, and a stream-only turn otherwise left `model=None` in the
            # very place the defect was observed.
            logger.debug(
                "harness.llm_call",
                agent=config.name,
                agent_role=config.role,
                model=initial_model,
                attempt=attempt + 1,
                max_retries=config.max_retries,
                response_format=response_format or "text",
                prompt_version=prompt_version,
                requested_reasoning_effort=effort,
                requested_verbosity=verb,
                stream=True,
            )
            try:
                completion, forwarded = await self._stream_once(
                    llm=llm,
                    config=config,
                    cached_messages=cached_messages,
                    resolved_model=resolved_model,
                    response_format=response_format,
                    response_model=response_model,
                    response_schema=response_schema,
                    on_delta=on_delta,
                    max_tokens=max_tokens,
                    call_timeout=call_timeout,
                    reasoning_effort=effort,
                    verbosity=verb,
                    initial_model=initial_model,
                    prompt_version=prompt_version,
                    attempt=attempt + 1,
                )
                return completion
            except CostBudgetExceededError, BudgetExhaustedError, StructuredOutputUnsupportedError, LLMRefusalError:
                # Non-retryable by construction: the budget is already gone, and a refusal
                # is the same answer to the same prompt (C25) — a backoff loop would only
                # spend a second call for the same decline.
                raise
            except CircuitOpenError as exc:
                raise AgentExecutionError(f"LLM provider circuit open: {exc}") from exc
            except TimeoutError as exc:
                # Keep the typed timeout for the shared retry predicate; wrap only when
                # giving up — wrapping early made every stream timeout ``AgentExecutionError``
                # and silently disabled retries (non-transient by policy).
                last_error = exc
            except Exception as exc:  # noqa: BLE001  # stream retry captures provider failure (030)
                last_error = exc

            can_retry = (
                attempt < policy.max_attempts - 1
                and not forwarded
                and last_error is not None
                and _is_retryable_llm_call(last_error)
            )
            agent_metrics.record_error(config.role, "llm_stream_attempt_failed")
            logger.warning(
                "llm.stream_attempt_failed",
                agent=config.name,
                agent_role=config.role,
                model=resolved_model,
                attempt=attempt + 1,
                max_retries=config.max_retries,
                error_type=type(last_error).__name__ if last_error else "unknown",
                retrying=can_retry,
                forwarded=forwarded,
            )
            if not can_retry:
                break
            await asyncio.sleep(shared_backoff_seconds(policy, attempt=attempt))

        if isinstance(last_error, TimeoutError):
            raise AgentExecutionError(f"LLM stream timed out after {call_timeout:g}s") from last_error
        if isinstance(last_error, AgentExecutionError):
            raise last_error
        raise AgentExecutionError(
            f"LLM stream failed after {config.max_retries} attempts: {_describe_llm_error(last_error)}",
        ) from last_error

    def _reject_dirty_handoff(self, *, role: str, input: AgentInput) -> AgentOutput | None:
        """W7.1 isolation gate — fail-closed on pollution / keys outside allow-list."""
        parent_role = (input.context.get("_parent_role") or "").strip()
        if not parent_role:
            return None
        dirty = assert_fresh_handoff_context(input.context)
        if dirty:
            agent_metrics.record_error(role, "DirtyParentContext")
            return AgentOutput(
                task_id=input.task_id,
                status="failure",
                confidence=0.0,
                output=_empty_output_payload(input.task_id),
                error_message=f"forbidden parent dump keys: {dirty}",
            )
        parent_chars = int(input.context.get("_parent_context_chars") or "0")
        child_chars = context_char_len(input.context) + len(input.instruction)
        agent_metrics.record_subagent_context_ratio(
            parent_role=parent_role,
            child_role=role,
            ratio=context_ratio(child_chars=child_chars, parent_chars=parent_chars),
        )
        return None

    async def _prepare_agent_input(self, agent: BaseAgent, input: AgentInput, *, role: str) -> AgentInput | AgentOutput:
        """Redact + JIT context + compact; returns AgentOutput on context-build failure."""
        instruction = _redact_secret_fields(
            input.instruction,
            agent_type=role,
            stage="instruction",
        )
        if instruction != input.instruction:
            input = input.model_copy(update={"instruction": instruction})

        keys = agent.get_required_context_keys()
        missing = [key for key in keys if key not in input.context]
        if missing:
            thread_id = input.context.get("_thread_id", str(input.task_id))
            user_id = input.context.get("_user_id")
            try:
                built = await self._context_builder.build(
                    missing,
                    thread_id=thread_id,
                    user_id=user_id,
                    instruction=input.instruction,
                )
                input = input.model_copy(update={"context": {**input.context, **built}})
            except KeyError as exc:
                agent_metrics.record_error(role, "ContextBuildError")
                return AgentOutput(
                    task_id=input.task_id,
                    status="failure",
                    confidence=0.0,
                    output=_empty_output_payload(input.task_id),
                    error_message=str(exc),
                )

        input = self._redact_context_secrets(input, agent_type=role, stage="assembled_context")
        input = await self._maybe_compact_context(agent, input)
        return self._redact_context_secrets(input, agent_type=role, stage="compacted_context")

    async def _verify_after_run(
        self,
        agent: BaseAgent,
        output: AgentOutput,
        *,
        role: AgentRole,
    ) -> tuple[AgentOutput, str]:
        """Schema gate then agent.verify (W8.4 before LLM-judge)."""
        mismatch = check_agent_output_schema(
            role=role,
            payload=output.output,
            status=output.status,
        )
        if mismatch is not None:
            output = output.model_copy(
                update={
                    "status": "failure",
                    "error_message": f"schema_mismatch:{mismatch}",
                    "confidence": 0.0,
                }
            )
            agent_metrics.record_human_escalation(f"verify_failed_{role}")
            return output, f"schema_mismatch:{mismatch}"

        if not await agent.verify(output) and output.status == "success":
            output = output.model_copy(update={"status": "partial"})
            agent_metrics.record_human_escalation(f"verify_failed_{role}")
            verify_result = "failed"
        else:
            verify_result = "passed"

        if output.confidence < agent._config.confidence_threshold and output.status == "success":
            output = output.model_copy(update={"status": "partial"})
            agent_metrics.record_human_escalation(f"low_confidence_{role}")
        return output, verify_result

    @traceable(name="agent.run")
    async def execute_with_guardrails(
        self,
        agent: BaseAgent,
        input: AgentInput,
    ) -> AgentOutput:
        """Domain agent path: JIT context → secret redaction → run → schema → verify."""
        role = agent._config.role
        agent_metrics.record_node_execution(role, "harness_execute")

        dirty = self._reject_dirty_handoff(role=role, input=input)
        if dirty is not None:
            return dirty

        prepared = await self._prepare_agent_input(agent, input, role=role)
        if isinstance(prepared, AgentOutput):
            return prepared
        input = prepared

        try:
            output = await asyncio.wait_for(
                agent.run(input),
                timeout=agent._config.timeout_seconds,
            )
        except TimeoutError:
            agent_metrics.record_error(role, "TimeoutError")
            output = AgentOutput(
                task_id=input.task_id,
                status="failure",
                confidence=0.0,
                output=_empty_output_payload(input.task_id),
                error_message=f"{AGENT_TIMEOUT_MARKER} {agent._config.timeout_seconds}s",
            )
            _stamp_agent_run_span(role=role, status=output.status, verify_result="error")
            return output
        except BudgetExhaustedError:
            # SPEC-007 §3: escaping as a typed outcome, not as a "failure" AgentOutput. The
            # node runtime turns it into the terminal answer; a failure payload would let
            # the pipeline keep prompting a model that has no budget left.
            agent_metrics.record_error(role, "BudgetExhaustedError")
            raise
        except Exception as exc:
            agent_metrics.record_error(role, type(exc).__name__)
            logger.exception("harness.run_failed", agent=role, task_id=str(input.task_id))
            output = AgentOutput(
                task_id=input.task_id,
                status="failure",
                confidence=0.0,
                output=_empty_output_payload(input.task_id),
                error_message=str(exc),
            )
            _stamp_agent_run_span(role=role, status=output.status, verify_result="error")
            return output

        output, verify_result = await self._verify_after_run(agent, output, role=role)
        _stamp_agent_run_span(role=role, status=output.status, verify_result=verify_result)
        return output

    def _redact_context_secrets(
        self,
        input: AgentInput,
        *,
        agent_type: str,
        stage: str,
    ) -> AgentInput:
        """Mask secret-shaped substrings in every string context value (020).

        Context is assembled history/derived data (including ``dialog_window_json``),
        so a credential that slipped into an earlier turn must not poison the whole
        thread — it is redacted here, on every read, rather than hard-failing.
        """
        redacted: dict[str, str] = {}
        changed = False
        for key, value in input.context.items():
            if isinstance(value, str):
                masked = redact_text(value)
                if masked != value:
                    agent_metrics.record_secret_redaction(
                        agent_type=agent_type,
                        stage=f"{stage}.{key}",
                    )
                    logger.warning(
                        "harness.secret_redacted",
                        agent=agent_type,
                        stage=stage,
                        context_key=key,
                        rules=list(secret_pattern_labels(value)),
                    )
                    redacted[key] = masked
                    changed = True
        if not changed:
            return input
        return input.model_copy(update={"context": {**input.context, **redacted}})

    async def _maybe_compact_context(self, agent: BaseAgent, input: AgentInput) -> AgentInput:
        """Compact dialog at 80% tier budget; preserve goal/plan/last_results (065).

        Graph agents carry dialog as ``dialog_window_json`` (DialogTurnWindow). Legacy
        ``history`` plain text remains supported for non-graph callers.
        """
        dialog_key, dialog_text = _dialog_for_compact(input.context)
        if dialog_text is None:
            return input
        thread_id = (input.context.get("_thread_id") or str(input.task_id)).strip()
        user_id = input.context.get("_user_id")
        result = await self._context_builder.compact(
            CompactRequest(
                dialog=dialog_text,
                goal=input.context.get("goal", ""),
                plan=input.context.get("plan", ""),
                last_results=input.context.get("last_results", ""),
                model_tier=agent._config.model_tier,
                thread_id=thread_id,
                user_id=user_id if isinstance(user_id, str) else None,
            )
        )
        if not result.did_compact:
            return input
        updated = {
            **input.context,
            "goal": result.goal,
            "plan": result.plan,
            "last_results": result.last_results,
        }
        if dialog_key == "dialog_window_json":
            updated["dialog_window_json"] = _compacted_dialog_window_json(
                thread_id=thread_id,
                compacted_dialog=result.dialog,
            )
        else:
            updated["history"] = result.dialog
        return input.model_copy(update={"context": updated})


def _dialog_for_compact(context: dict[str, str]) -> tuple[str, str | None]:
    """Pick the dialog key and flat text for ContextBuilder.compact."""
    raw_window = context.get("dialog_window_json")
    if isinstance(raw_window, str) and raw_window.strip():
        flat = _flatten_dialog_window_json(raw_window)
        if flat:
            return "dialog_window_json", flat
    history = context.get("history")
    if isinstance(history, str) and history.strip():
        return "history", history
    return "history", None


def _flatten_dialog_window_json(raw: str) -> str:
    """Serialize a DialogTurnWindow JSON payload into role:content lines."""
    from palatium_ai.domain.dialog.history import history_messages, render_history_block
    from palatium_ai.domain.memory.turns import DialogTurnWindow

    try:
        window = DialogTurnWindow.model_validate_json(raw)
    except Exception:  # noqa: BLE001  # malformed window → skip compact, do not brick the turn
        return ""
    # Same owner as every other window→prompt path (SPEC-003): protocol markers never
    # reach the summarizer, and whole turns are never cut mid-sentence (I4/I5).
    return render_history_block(history_messages(window))


def _compacted_dialog_window_json(*, thread_id: str, compacted_dialog: str) -> str:
    """Replace the window with a single system turn holding the compact summary."""
    from uuid import uuid4

    from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow

    text = compacted_dialog.strip() or "(compacted)"
    window = DialogTurnWindow(
        thread_id=thread_id,
        turns=(
            DialogTurn(
                id=uuid4(),
                thread_id=thread_id,
                role="system",
                content=text[:50_000],
                seq=0,
            ),
        ),
        limit=12,
    )
    return window.model_dump_json()


def _empty_output_payload(task_id: object) -> BaseModel:
    from pydantic import BaseModel, Field

    class _HarnessFailureOutput(BaseModel):
        model_config = {"frozen": True}

        task_id: str = Field(default_factory=lambda: str(task_id))

    return _HarnessFailureOutput()


def _describe_llm_error(exc: BaseException | None) -> str:
    """Exception type plus text, so a provider timeout is not logged as an empty string.

    ``httpx``/``openai`` timeouts stringify to ``''``: the first real turn of 20.11.2026
    read ``LLM call failed after 1 attempts: `` and the 10 s classifier timeout could
    only be guessed from the duration. The type name is always present, and a bare
    ``<no message>`` keeps the absence explicit instead of looking truncated.
    """
    if exc is None:
        return "unknown"
    detail = str(exc).strip()
    name = type(exc).__name__
    return f"{name}: {detail}" if detail else f"{name}: <no message>"


def _is_retryable_llm_call(exc: BaseException) -> bool:
    """Shared retry predicate — permanent / budget / circuit never retry (W8.3)."""
    if isinstance(
        exc,
        (BudgetExhaustedError, CostBudgetExceededError, StructuredOutputUnsupportedError, CircuitOpenError),
    ):
        return False
    return is_transient_llm_error(exc)


def _note_model_request() -> None:
    """Count one chat request for the turn budget (SPEC-004 §10 п.4).

    Called at the single-request boundary, before the provider is touched: a failed
    attempt is still a request the turn paid for, and a budget that only saw successful
    completions would forgive exactly the retry loop it exists to bound (050).
    """
    collector = get_turn_token_collector()
    if collector is not None:
        collector.note_attempt()


def _resolve_llm_controls(
    config: AgentConfig,
    *,
    reasoning_effort: ReasoningEffort | None,
    verbosity: TextVerbosity | None,
) -> tuple[ReasoningEffort, TextVerbosity | None]:
    """Resolve depth vs length dials independently (call override > config > tier)."""
    effort = (
        reasoning_effort
        if reasoning_effort is not None
        else config.reasoning_effort
        if config.reasoning_effort is not None
        else ReasoningEffortPolicy.for_model_tier(config.model_tier)
    )
    verb = verbosity if verbosity is not None else config.verbosity
    return effort, verb


def _logged_model(config: AgentConfig, llm: LLMPort) -> str:
    """Model that will actually be requested — never ``None`` (SPEC-006 §1, 040).

    ``config.llm_model`` (явный override агента) важнее: именно он уходит в
    ``llm.generate(model=...)``. Иначе факт берётся у адаптера — он уже разрешил алиас при
    конструировании, поэтому лог не может разойтись с запросом. ``getattr`` — граница для
    сторонних double-портов, которым свойство ещё не добавлено; для прод-адаптеров его
    наличие проверяет контрактный тест, а не молчание.
    """
    explicit = (config.llm_model or "").strip()
    if explicit:
        return explicit
    return (getattr(llm, "resolved_model", "") or "").strip() or "unknown"


def _prompt_version_for_role(role: str) -> str:
    """SHA-16 of the agent prompts.py (W8.7) — logged on every LLM call."""
    from pathlib import Path

    from palatium_ai.application.agents.evals.constitution_hash import prompt_file_version

    agents_root = Path(__file__).resolve().parent
    candidates: tuple[Path, ...]
    if role == "context_enricher":
        candidates = (
            agents_root / "context_enricher" / "continuation" / "prompts.py",
            agents_root / "context_enricher" / "weaving" / "prompts.py",
        )
    else:
        candidates = (agents_root / role / "prompts.py",)
    for path in candidates:
        if path.is_file():
            return prompt_file_version(path)
    return "unknown"


def _stamp_agent_run_span(*, role: str, status: str, verify_result: str) -> None:
    """Attach role/status/verify_result to the current ``agent.run`` span (W8.2)."""
    try:
        from opentelemetry import trace
    except ImportError:  # pragma: no cover
        return
    span = trace.get_current_span()
    if span is None or not span.is_recording():
        return
    set_attributes = getattr(span, "set_attributes", None)
    if not callable(set_attributes):
        return
    set_attributes(
        {
            "agent.role": role,
            "agent.status": status,
            "agent.verify_result": verify_result,
        }
    )
