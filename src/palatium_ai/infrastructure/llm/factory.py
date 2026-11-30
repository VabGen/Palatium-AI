# src/palatium_ai/infrastructure/llm/factory.py

"""Фабрика LLM-адаптеров с явной инъекцией настроек и fallback-цепочкой."""

from __future__ import annotations

import time

from typing import TYPE_CHECKING

import structlog

from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.resilience import CircuitOpenError, ConsecutiveFailureCircuit
from palatium_ai.domain.llm.controls import ReasoningEffort, TextVerbosity
from palatium_ai.domain.llm.errors import StructuredOutputUnsupportedError, VisionUnsupportedError

from .litellm_adapter import LiteLLMAdapter

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping
    from typing import Any

    from pydantic import BaseModel

    from palatium_ai.core.config.llm.base import LLMProviderConfig
    from palatium_ai.core.config.settings import Settings
    from palatium_ai.domain.agents.agent_config import AgentConfig
    from palatium_ai.domain.llm.models import (
        ChatMessage,
        LLMCompletion,
        LLMResponseFormat,
        LLMStreamDelta,
    )
    from palatium_ai.domain.ports.llm import LLMPort
    from palatium_ai.domain.ports.vision import VisionImageSourcePort

logger = structlog.get_logger(__name__)

_SUPPORTED_PROVIDERS: frozenset[str] = frozenset({"openai", "anthropic", "ollama", "qwen", "gateway"})
# One log line per missing-key provider per process (wiring calls this per agent).
_SKIPPED_NO_KEY_LOGGED: set[str] = set()
# Fallbacks when Settings has no observability block (unit tests, ad-hoc factories).
_FALLBACK_FAILURES_TO_OPEN = 3
_FALLBACK_OPEN_SECONDS = 30.0
# Prometheus label for palatium_circuit_breaker_state (040: single label `target`).
_LLM_CIRCUIT_PREFIX = "llm:"


def _has_images(messages: list[ChatMessage]) -> bool:
    """True when the call must go to a vision alias (ADR 0007)."""
    return any(message.image_parts for message in messages)


class LLMClientFactory:
    """Создаёт LLMPort для указанного провайдера.

    Owns the per-provider circuit breakers. State is keyed by provider name and lives
    on the factory, which the composition root creates once — so a provider that is
    failing fast for one agent is skipped fast for every other agent too.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        vision_image_source: VisionImageSourcePort | None = None,
    ) -> None:
        self._settings = settings
        self._circuits: dict[str, ConsecutiveFailureCircuit] = {}
        # Optional on purpose: without attachment ports there is nowhere to read image
        # bytes from, so an image call is refused at the adapter (fail-closed).
        self._vision_image_source = vision_image_source

    def _circuit_for(self, provider: str) -> ConsecutiveFailureCircuit:
        """Shared breaker for one provider (thresholds from ObservabilityConfig)."""
        circuit = self._circuits.get(provider)
        if circuit is None:
            observability = getattr(self._settings, "observability", None)
            circuit = ConsecutiveFailureCircuit(
                failures_to_open=int(getattr(observability, "circuit_failures_to_open", _FALLBACK_FAILURES_TO_OPEN)),
                open_seconds=float(getattr(observability, "circuit_open_seconds", _FALLBACK_OPEN_SECONDS)),
            )
            self._circuits[provider] = circuit
        return circuit

    def get_client(self, provider_name: str | None = None) -> LLMPort:
        """Возвращает адаптер для провайдера (или default из настроек)."""
        resolved = provider_name or self._settings.llm.default_provider
        if resolved not in _SUPPORTED_PROVIDERS:
            raise ValueError(f"Unknown provider: {resolved}")

        config: LLMProviderConfig = getattr(self._settings.llm, resolved)
        return LiteLLMAdapter(
            config,
            vision_model=self._vision_model(),
            image_source=self._vision_image_source,
        )

    def _vision_model(self) -> str | None:
        """Vision alias from settings; tolerant of settings stubs in unit tests."""
        llm = getattr(self._settings, "llm", None)
        alias = getattr(llm, "vision_model", None)
        if not isinstance(alias, str):
            return None
        return alias.strip() or None

    @staticmethod
    def _provider_has_credentials(settings_llm: object, provider_name: str) -> bool:
        """Skip key-gated fallbacks when the API key is empty (avoids noisy failovers)."""
        config = getattr(settings_llm, provider_name, None)
        if config is None:
            return True
        get_key = getattr(config, "get_api_key", None)
        if not callable(get_key):
            return True
        key = get_key()
        if provider_name in {"openai", "anthropic", "qwen"}:
            return bool(key and str(key).strip())
        return True

    def get_client_for_agent(self, agent_config: AgentConfig) -> LLMPort:
        """Resolve client: agent override → tier → default, then wrap fallback chain."""
        tier = self._settings.llm.resolve_tier_binding(agent_config.model_tier)
        primary = agent_config.llm_provider or tier.provider or self._settings.llm.default_provider
        model = agent_config.llm_model or tier.model
        chain = self._settings.llm.build_provider_chain(primary)
        env = self._settings.app.environment
        is_single_gateway = chain == ("gateway",)
        if env in {"staging", "production"} and len(chain) < 2 and not is_single_gateway:
            msg = "LLM fallback chain must include >=2 providers in staging/production"
            raise RuntimeError(msg)
        if len(chain) < 2:
            logger.debug(
                "llm.fallback.chain_short",
                primary=primary,
                hint="Set LLM_FALLBACK_PROVIDERS to enable 2+ provider failover",
            )

        adapters: list[tuple[str, LLMPort]] = []
        for provider in chain:
            if not self._provider_has_credentials(self._settings.llm, provider):
                if provider not in _SKIPPED_NO_KEY_LOGGED:
                    _SKIPPED_NO_KEY_LOGGED.add(provider)
                    logger.warning(
                        "llm.fallback.provider_skipped_no_key",
                        provider=provider,
                        hint=(f"Set {provider.upper()}_API_KEY or remove {provider!r} from LLM_FALLBACK_PROVIDERS"),
                    )
                continue
            try:
                adapters.append((provider, self.get_client(provider)))
            except Exception as exc:  # noqa: BLE001  # an unusable provider is skipped in the fallback chain (020)
                logger.warning(
                    "llm.fallback.provider_unavailable",
                    provider=provider,
                    error=str(exc),
                )

        if not adapters:
            raise ValueError(f"No usable LLM providers in chain starting with {primary!r}")

        if env in {"staging", "production"} and len(adapters) < 2 and not is_single_gateway:
            msg = "LLM fallback chain must resolve to >=2 credentialed providers in staging/production"
            raise RuntimeError(msg)

        if len(adapters) == 1:
            port = adapters[0][1]
            return _AgentModelLLMAdapter(port, model) if model else port

        circuits = {provider: self._circuit_for(provider) for provider, _ in adapters}
        return _FallbackChainLLMAdapter(adapters, primary_model=model, circuits=circuits)


class _AgentModelLLMAdapter:
    """Обёртка: подставляет model override из AgentConfig / tier map."""

    def __init__(self, inner: LLMPort, model_override: str) -> None:
        self._inner = inner
        self._model_override = model_override

    @property
    def resolved_model(self) -> str:
        """The override this wrapper forces onto every call."""
        return self._model_override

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
        return await self._inner.generate(
            messages,
            model=model or self._model_override,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
            response_model=response_model,
            response_schema=response_schema,
            timeout_seconds=timeout_seconds,
            reasoning_effort=reasoning_effort,
            verbosity=verbosity,
        )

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
        async for delta in self._inner.generate_stream(
            messages,
            model=model or self._model_override,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
            response_model=response_model,
            response_schema=response_schema,
            timeout_seconds=timeout_seconds,
            reasoning_effort=reasoning_effort,
            verbosity=verbosity,
        ):
            yield delta


class _FallbackChainLLMAdapter:
    """Try providers in order; model override applies only to the primary entry.

    Per-provider circuit breakers make a dead provider cheap to skip: without them,
    every call pays the full provider timeout before failing over (see 020).
    """

    def __init__(
        self,
        adapters: list[tuple[str, LLMPort]],
        *,
        primary_model: str | None,
        circuits: dict[str, ConsecutiveFailureCircuit] | None = None,
    ) -> None:
        self._adapters = adapters
        self._primary_model = primary_model
        self._circuits: dict[str, ConsecutiveFailureCircuit] = dict(circuits or {})

    @property
    def resolved_model(self) -> str:
        """Primary entry's model: what the first attempt asks for.

        Фолбэк может ответить другой моделью (её называет ``completion.model``); здесь же
        фиксируется модель *первой* попытки, чтобы «вызвали не ту модель» отличалось от
        «модель плоха» без реконструкции по спанам (SPEC-006 §6).
        """
        if not self._adapters:
            return ""
        return self._adapters[0][1].resolved_model

    def _circuit(self, provider: str) -> ConsecutiveFailureCircuit:
        circuit = self._circuits.get(provider)
        if circuit is None:
            circuit = ConsecutiveFailureCircuit()
            self._circuits[provider] = circuit
        return circuit

    def _acquire(self, provider: str, errors: list[str], open_circuits: list[tuple[str, float]]) -> bool:
        """Claim permission to call ``provider``; record why when refused.

        ``is_open`` is a pure read (it may promote open → half_open); ``allow_request``
        is what consumes the single half-open probe, so it must run exactly once.
        """
        circuit = self._circuit(provider)
        now = time.monotonic()
        if circuit.is_open(now):
            agent_metrics.record_circuit_state(f"{_LLM_CIRCUIT_PREFIX}{provider}", circuit.state_code())
            retry_after = max(0.0, circuit.open_until - now)
            open_circuits.append((provider, retry_after))
            errors.append(f"{provider}: circuit open (retry after ~{retry_after:.0f}s)")
            return False
        if not circuit.allow_request(now):
            # Lost the half-open probe race against a concurrent call.
            errors.append(f"{provider}: half-open probe already in flight")
            return False
        return True

    def _record(self, provider: str, *, failed: bool) -> None:
        circuit = self._circuit(provider)
        if failed:
            circuit.record_failure(time.monotonic())
        else:
            circuit.record_success()
        agent_metrics.record_circuit_state(f"{_LLM_CIRCUIT_PREFIX}{provider}", circuit.state_code())

    def _capture_provider_failure(
        self,
        provider: str,
        exc: Exception,
        errors: list[str],
        unsupported: list[StructuredOutputUnsupportedError],
        unsupported_vision: list[VisionUnsupportedError],
    ) -> None:
        """Record an outage. Capability gaps are not outages and must not open the breaker."""
        if isinstance(exc, StructuredOutputUnsupportedError):
            unsupported.append(exc)
            errors.append(f"{provider}: structured output unsupported")
            logger.warning("llm.structured_output_unsupported", provider=provider)
            return
        if isinstance(exc, VisionUnsupportedError):
            unsupported_vision.append(exc)
            errors.append(f"{provider}: image messages unsupported")
            logger.warning("llm.vision_unsupported", provider=provider)
            return
        self._record(provider, failed=True)
        errors.append(f"{provider}: {exc}")

    def _raise_exhausted(
        self,
        errors: list[str],
        open_circuits: list[tuple[str, float]],
        unsupported: list[StructuredOutputUnsupportedError] | None = None,
        unsupported_vision: list[VisionUnsupportedError] | None = None,
    ) -> None:
        """Fail fast when every provider is breaker-open; otherwise report real errors."""
        pending = unsupported or []
        pending_vision = unsupported_vision or []
        if pending and len(pending) == len(errors) and not open_circuits:
            raise StructuredOutputUnsupportedError(
                "provider chain rejected json_schema structured output",
            ) from pending[-1]
        if pending_vision and len(pending_vision) == len(errors) and not open_circuits:
            raise VisionUnsupportedError(
                "no provider in the chain accepts image messages",
            ) from pending_vision[-1]
        if open_circuits and len(open_circuits) == len(self._adapters):
            provider, retry_after = min(open_circuits, key=lambda item: item[1])
            raise CircuitOpenError(
                f"{_LLM_CIRCUIT_PREFIX}{provider}",
                retry_after_seconds=retry_after,
            )
        raise RuntimeError("All LLM providers in fallback chain failed: " + " | ".join(errors))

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
        if _has_images(messages) and len(self._adapters) > 1:
            # Owner decision (2026-10-25): a vision alias is provider-scoped, so there is
            # no meaningful fallback. Failing over to a text-only model would silently
            # answer about a picture it never saw (ADR 0007).
            return await self._generate_primary(
                messages,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=response_format,
                response_model=response_model,
                response_schema=response_schema,
                timeout_seconds=timeout_seconds,
                reasoning_effort=reasoning_effort,
                verbosity=verbosity,
            )
        errors: list[str] = []
        open_circuits: list[tuple[str, float]] = []
        unsupported: list[StructuredOutputUnsupportedError] = []
        unsupported_vision: list[VisionUnsupportedError] = []
        for index, (provider, port) in enumerate(self._adapters):
            if not self._acquire(provider, errors, open_circuits):
                continue
            model_arg = model
            if model_arg is None and index == 0:
                model_arg = self._primary_model
            try:
                completion = await port.generate(
                    messages,
                    model=model_arg,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    response_format=response_format,
                    response_model=response_model,
                    response_schema=response_schema,
                    timeout_seconds=timeout_seconds,
                    reasoning_effort=reasoning_effort,
                    verbosity=verbosity,
                )
            except Exception as exc:  # noqa: BLE001  # provider failure moves to the next in the chain (020)
                self._capture_provider_failure(provider, exc, errors, unsupported, unsupported_vision)
                logger.warning(
                    "llm.fallback.try_next",
                    provider=provider,
                    attempt=index + 1,
                    error=str(exc),
                )
                continue
            self._record(provider, failed=False)
            if index > 0:
                agent_metrics.record_llm_fallback(to_provider=provider)
                logger.warning(
                    "llm.fallback.used",
                    provider=provider,
                    attempt=index + 1,
                    chain_size=len(self._adapters),
                )
            return completion
        self._raise_exhausted(errors, open_circuits, unsupported, unsupported_vision)
        raise AssertionError("unreachable: _raise_exhausted always raises")  # pragma: no cover

    async def _generate_primary(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None,
        temperature: float | None,
        max_tokens: int | None,
        response_format: LLMResponseFormat | None,
        response_model: type[BaseModel] | None,
        response_schema: Mapping[str, Any] | None = None,
        timeout_seconds: float | None,
        reasoning_effort: ReasoningEffort | None = None,
        verbosity: TextVerbosity | None = None,
    ) -> LLMCompletion:
        """Image call: only the primary provider, no failover, typed failures intact."""
        provider, port = self._adapters[0]
        errors: list[str] = []
        open_circuits: list[tuple[str, float]] = []
        if not self._acquire(provider, errors, open_circuits):
            self._raise_exhausted(errors, open_circuits)
        try:
            completion = await port.generate(
                messages,
                model=model or self._primary_model,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=response_format,
                response_model=response_model,
                response_schema=response_schema,
                timeout_seconds=timeout_seconds,
                reasoning_effort=reasoning_effort,
                verbosity=verbosity,
            )
        except Exception as exc:  # vision failure is reported, not retried elsewhere (020)
            self._record(provider, failed=not isinstance(exc, VisionUnsupportedError))
            raise
        self._record(provider, failed=False)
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
        if _has_images(messages) and len(self._adapters) > 1:
            # Same rule as ``generate``: a stream with images never fails over (ADR 0007).
            async for delta in self._stream_primary(
                messages,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=response_format,
                response_model=response_model,
                response_schema=response_schema,
                timeout_seconds=timeout_seconds,
                reasoning_effort=reasoning_effort,
                verbosity=verbosity,
            ):
                yield delta
            return
        errors: list[str] = []
        open_circuits: list[tuple[str, float]] = []
        unsupported: list[StructuredOutputUnsupportedError] = []
        unsupported_vision: list[VisionUnsupportedError] = []
        for index, (provider, port) in enumerate(self._adapters):
            if not self._acquire(provider, errors, open_circuits):
                continue
            model_arg = model
            if model_arg is None and index == 0:
                model_arg = self._primary_model
            try:
                stream = port.generate_stream(
                    messages,
                    model=model_arg,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    response_format=response_format,
                    response_model=response_model,
                    response_schema=response_schema,
                    timeout_seconds=timeout_seconds,
                    reasoning_effort=reasoning_effort,
                    verbosity=verbosity,
                )
                async for delta in stream:
                    yield delta
            except Exception as exc:  # noqa: BLE001  # stream provider failure moves to the next in the chain (020)
                self._capture_provider_failure(provider, exc, errors, unsupported, unsupported_vision)
                logger.warning(
                    "llm.fallback.stream_try_next",
                    provider=provider,
                    attempt=index + 1,
                    error=str(exc),
                )
                continue
            self._record(provider, failed=False)
            if index > 0:
                agent_metrics.record_llm_fallback(to_provider=provider)
                logger.warning(
                    "llm.fallback.stream_used",
                    provider=provider,
                    attempt=index + 1,
                    chain_size=len(self._adapters),
                )
            return
        self._raise_exhausted(errors, open_circuits, unsupported, unsupported_vision)

    async def _stream_primary(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None,
        temperature: float | None,
        max_tokens: int | None,
        response_format: LLMResponseFormat | None,
        response_model: type[BaseModel] | None,
        response_schema: Mapping[str, Any] | None = None,
        timeout_seconds: float | None,
        reasoning_effort: ReasoningEffort | None = None,
        verbosity: TextVerbosity | None = None,
    ) -> AsyncIterator[LLMStreamDelta]:
        """Image stream: primary only, no failover (ADR 0007)."""
        provider, port = self._adapters[0]
        errors: list[str] = []
        open_circuits: list[tuple[str, float]] = []
        if not self._acquire(provider, errors, open_circuits):
            self._raise_exhausted(errors, open_circuits)
        try:
            stream = port.generate_stream(
                messages,
                model=model or self._primary_model,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=response_format,
                response_model=response_model,
                response_schema=response_schema,
                timeout_seconds=timeout_seconds,
                reasoning_effort=reasoning_effort,
                verbosity=verbosity,
            )
            async for delta in stream:
                yield delta
        except Exception as exc:  # vision failure is reported, not retried elsewhere (020)
            self._record(provider, failed=not isinstance(exc, VisionUnsupportedError))
            raise
        self._record(provider, failed=False)


def create_llm_client(settings: Settings, provider_name: str | None = None) -> LLMPort:
    """Создаёт LLM-адаптер для указанного провайдера."""
    return LLMClientFactory(settings).get_client(provider_name)
