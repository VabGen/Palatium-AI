# src/palatium_ai/application/agents/evals/hardening/recording_llm.py

"""An ``LLMPort`` decorator that proves the prompt swap and enforces the cost ceiling.

Two jobs, one wrapper:

* **Witness.** A swap that silently misses a call site turns an A/B run into "new text
  versus new text" — a green verdict that measures nothing. Every outgoing message is
  checked for the expected text (at least one call) and the forbidden text (never).
* **Ledger.** The price is resolved *before* the call, so a model with no price card
  stops the run while it is still free to stop (MASTER_PLAN §9.8).
"""

from __future__ import annotations

import json

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from palatium_ai.application.agents.evals.hardening.pricing import (
    CostLedger,
    ModelPrice,
    UnpricedModelError,
    estimate_tokens,
    resolve_price,
)
from palatium_ai.application.agents.evals.hardening.prompt_source import PromptSubstitutionError
from palatium_ai.core.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping
    from typing import Any

    from pydantic import BaseModel

    from palatium_ai.domain.llm.controls import ReasoningEffort, TextVerbosity
    from palatium_ai.domain.llm.models import (
        ChatMessage,
        LLMCompletion,
        LLMResponseFormat,
        LLMStreamDelta,
    )
    from palatium_ai.domain.ports.llm import LLMPort

logger = get_logger(__name__)

#: Completion budget assumed when the caller passed no ``max_tokens``. Used only for the
#: pre-call ceiling check; the actual usage replaces it once the provider answers.
DEFAULT_OUTPUT_TOKEN_RESERVE = 1024


@dataclass(slots=True)
class PromptWitness:
    """Expected and forbidden prompt texts for one side of a comparison.

    ``system_*`` covers the same question restricted to ``role == "system"`` messages: the
    system prompt is the surface under test, so "the marker appeared somewhere in the
    conversation" is weaker evidence than "the system message carried it". A/B runs whose
    swapped pair includes a *user*-message builder (``text_ingestor``) leave ``system_*``
    empty for that marker instead of demanding it in the wrong turn.
    """

    expected: tuple[str, ...] = ()
    forbidden: tuple[str, ...] = ()
    system_expected: tuple[str, ...] = ()
    system_forbidden: tuple[str, ...] = ()
    calls_with_expected: int = 0
    calls_with_forbidden: int = 0
    calls_with_system_expected: int = 0
    calls_with_system_forbidden: int = 0

    def observe(self, messages: list[ChatMessage]) -> PromptWitness:
        """Advance the counters by one call and return this observer.

        The counters live on the observer, not on the port: the plugin hands one witness
        to every wrapped port and reads it after the process exits. Returning a copy
        would leave that shared object at zero and make every run look unmeasured.
        """
        joined = "\n".join(message.content for message in messages)
        system = "\n".join(message.content for message in messages if message.role == "system")
        self.calls_with_expected += int(any(text and text in joined for text in self.expected))
        self.calls_with_forbidden += int(any(text and text in joined for text in self.forbidden))
        self.calls_with_system_expected += int(any(text and text in system for text in self.system_expected))
        self.calls_with_system_forbidden += int(any(text and text in system for text in self.system_forbidden))
        return self

    def assert_substituted(self) -> None:
        """Raise when no call carried the expected text or one carried the forbidden one.

        Raises:
            PromptSubstitutionError: the measurement would compare a text with itself or
                with a third text, so its verdict has no meaning.
        """
        if self.calls_with_forbidden:
            msg = f"{self.calls_with_forbidden} call(s) carried the forbidden prompt text — swap missed a call site"
            raise PromptSubstitutionError(msg)
        if self.calls_with_system_forbidden:
            msg = f"{self.calls_with_system_forbidden} call(s) carried the forbidden text in a system message"
            raise PromptSubstitutionError(msg)
        if self.expected and not self.calls_with_expected:
            msg = "no call carried the expected prompt text — the model never saw the variant under test"
            raise PromptSubstitutionError(msg)
        if self.system_expected and not self.calls_with_system_expected:
            msg = "no system message carried the expected prompt text — the variant never reached the system prompt"
            raise PromptSubstitutionError(msg)


@dataclass(slots=True)
class CallRecord:
    """One measured LLM call, written to the JSONL log and summed into the artifact."""

    index: int
    model: str
    stream: bool
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    cost_source: str
    finish_reason: str | None
    #: Model id the evaluator asked for (``tier-small``). The provider may answer with a
    #: concrete upstream id (``gpt-4o-mini``) — ``model`` above is that answer, and keeping
    #: both is what makes a gateway's routing auditable after the fact.
    requested_model: str | None = None
    #: Version header the gateway reported for this call, when it reports one at all.
    gateway_version: str | None = None
    #: Characters in the response body — the body itself goes to the raw sink.
    content_chars: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "model": self.model,
            "requested_model": self.requested_model,
            "gateway_version": self.gateway_version,
            "stream": self.stream,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "cost_usd": self.cost_usd,
            "cost_source": self.cost_source,
            "finish_reason": self.finish_reason,
            "content_chars": self.content_chars,
        }


@dataclass(slots=True)
class RecordingLLM:
    """Wrap a real port: record calls, enforce the ceiling, verify the prompt text."""

    inner: LLMPort
    ledger: CostLedger
    witness: PromptWitness = field(default_factory=PromptWitness)
    overrides: dict[str, ModelPrice] = field(default_factory=dict)
    sink: Path | None = None
    default_output_tokens: int = DEFAULT_OUTPUT_TOKEN_RESERVE
    #: Force the model id on every call (evaluator choice), so the priced model and the
    #: model the provider sees cannot drift apart.
    forced_model: str | None = None
    #: Raw response bodies, one JSON object per call (a dev artifact, not a product log).
    raw_sink: Path | None = None
    #: Gateway version observed for this run (recorded per call so a later gateway swap
    #: cannot silently change the meaning of an old artifact).
    gateway_version: str | None = None
    records: list[CallRecord] = field(default_factory=list)
    _prices: dict[str, ModelPrice] = field(default_factory=dict)

    @property
    def resolved_model(self) -> str:
        return self.inner.resolved_model

    def _price_for(self, model: str) -> ModelPrice:
        if model in self._prices:
            return self._prices[model]
        price = resolve_price(model, overrides=self.overrides)
        if price is None:
            msg = (
                f"no authoritative price for model {model!r}: the run refuses to spend "
                "(pass --price-override or use a priced model)"
            )
            self.ledger.blocked_reason = msg
            raise UnpricedModelError(msg)
        self._prices[model] = price
        return price

    def _project(self, *, model: str, messages: list[ChatMessage], max_tokens: int | None) -> tuple[ModelPrice, int, float]:
        price = self._price_for(model)
        prompt_tokens = sum(estimate_tokens(message.content) for message in messages)
        completion_tokens = max_tokens or self.default_output_tokens
        projected = prompt_tokens * price.input_per_token + completion_tokens * price.output_per_token
        return price, prompt_tokens, projected

    def _write(self, record: CallRecord) -> None:
        self.records.append(record)
        if self.sink is None:
            return
        self.sink.parent.mkdir(parents=True, exist_ok=True)
        with self.sink.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record.as_dict(), ensure_ascii=False) + "\n")

    def _write_raw(self, record: CallRecord, content: str) -> None:
        """Persist the response body next to the call record (one JSON object per line)."""
        if self.raw_sink is None:
            return
        payload = {
            **record.as_dict(),
            "content": content,
        }
        self.raw_sink.parent.mkdir(parents=True, exist_ok=True)
        with self.raw_sink.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False) + "\n")

    def _write_failure(self, model: str, projected: float, exc: BaseException) -> None:
        """Record an attempt that produced no completion (the runner marks the trial partial).

        Only the exception *type* is persisted: a provider message can embed a URL or a
        key fragment, and the artifact is a file people copy around.
        """
        if self.sink is None and self.raw_sink is None:
            return
        payload = {
            "index": len(self.records),
            "model": model,
            "requested_model": model,
            "gateway_version": self.gateway_version,
            "stream": False,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "cost_usd": projected,
            "cost_source": "estimate_on_failure",
            "finish_reason": None,
            "content_chars": 0,
            "attempt_failed": True,
            "error_type": type(exc).__name__,
        }
        for target in (self.sink, self.raw_sink):
            if target is None:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False) + "\n")

    async def generate(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        response_schema: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        verbosity: TextVerbosity | None = None,
    ) -> LLMCompletion:
        self.witness = self.witness.observe(messages)
        resolved = self.forced_model or model or self.inner.resolved_model
        price, prompt_estimate, projected = self._project(model=resolved, messages=messages, max_tokens=max_tokens)
        self.ledger.check(projected)
        try:
            completion = await self.inner.generate(
                messages,
                model=self.forced_model or model,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=response_format,
                response_model=response_model,
                response_schema=response_schema,
                timeout_seconds=timeout_seconds,
                reasoning_effort=reasoning_effort,
                verbosity=verbosity,
            )
        except Exception as exc:
            # A failed call may still be billed by the provider; charge the reserved
            # estimate so the ceiling cannot be crossed by retries alone. The node must
            # also *know* the attempt produced no answer: the ledger alone cannot tell
            # "the model failed" from "the model answered badly".
            self.ledger.commit(projected)
            self._write_failure(resolved, projected, exc)
            raise
        prompt_tokens = completion.usage.prompt_tokens or prompt_estimate
        completion_tokens = completion.usage.completion_tokens or estimate_tokens(completion.content)
        if completion.cost_usd is not None:
            cost = completion.cost_usd
            source = "provider"
        else:
            cost = prompt_tokens * price.input_per_token + completion_tokens * price.output_per_token
            source = price.source
        self.ledger.commit(cost)
        record = CallRecord(
            index=len(self.records),
            model=completion.model or resolved,
            requested_model=resolved,
            gateway_version=self.gateway_version,
            stream=False,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost,
            cost_source=source,
            finish_reason=completion.finish_reason,
            content_chars=len(completion.content),
        )
        self._write(record)
        self._write_raw(record, completion.content)
        return completion

    async def generate_stream(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        response_schema: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        verbosity: TextVerbosity | None = None,
    ) -> AsyncIterator[LLMStreamDelta]:
        self.witness = self.witness.observe(messages)
        resolved = self.forced_model or model or self.inner.resolved_model
        price, prompt_estimate, projected = self._project(model=resolved, messages=messages, max_tokens=max_tokens)
        self.ledger.check(projected)
        prompt_tokens = prompt_estimate
        completion_tokens = 0
        cost: float | None = None
        finish_reason: str | None = None
        reported_model = resolved
        chunks: list[str] = []
        try:
            async for delta in self.inner.generate_stream(
                messages,
                model=self.forced_model or model,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=response_format,
                response_model=response_model,
                response_schema=response_schema,
                timeout_seconds=timeout_seconds,
                reasoning_effort=reasoning_effort,
                verbosity=verbosity,
            ):
                if delta.usage is not None:
                    prompt_tokens = delta.usage.prompt_tokens or prompt_tokens
                    completion_tokens = delta.usage.completion_tokens or completion_tokens
                if delta.cost_usd is not None:
                    cost = delta.cost_usd
                if delta.finish_reason is not None:
                    finish_reason = delta.finish_reason
                if delta.model:
                    reported_model = delta.model
                chunks.append(delta.content)
                yield delta
        except Exception as exc:
            self.ledger.commit(projected)
            self._write_failure(resolved, projected, exc)
            raise
        if completion_tokens == 0:
            completion_tokens = max(1, self.default_output_tokens // 4)
        if cost is None:
            cost = prompt_tokens * price.input_per_token + completion_tokens * price.output_per_token
            source = price.source
        else:
            source = "provider"
        self.ledger.commit(cost)
        content = "".join(chunks)
        record = CallRecord(
            index=len(self.records),
            model=reported_model,
            requested_model=resolved,
            gateway_version=self.gateway_version,
            stream=True,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost,
            cost_source=source,
            finish_reason=finish_reason,
            content_chars=len(content),
        )
        self._write(record)
        self._write_raw(record, content)


__all__ = ["DEFAULT_OUTPUT_TOKEN_RESERVE", "CallRecord", "PromptWitness", "RecordingLLM"]
