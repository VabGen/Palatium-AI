# src/palatium_ai/infrastructure/llm/litellm_adapter.py

"""LiteLLM-адаптер — единая реализация LLMPort для всех провайдеров."""

from __future__ import annotations

import base64
import math

from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

import structlog

from litellm import acompletion

from palatium_ai.core.logging.redact import redact_text
from palatium_ai.core.observability.llm_negotiation import report_negotiation
from palatium_ai.domain.llm.errors import StructuredOutputUnsupportedError, VisionUnsupportedError
from palatium_ai.domain.llm.models import (
    ChatMessage,
    DocumentPart,
    ImagePart,
    LLMCompletion,
    LLMResponseFormat,
    LLMStreamDelta,
    LLMUsage,
)
from palatium_ai.domain.llm.structured_output import provider_schema
from palatium_ai.infrastructure.llm.capabilities import (
    AXIS_REASONING_EFFORT,
    AXIS_VERBOSITY,
    LLMParams,
    caps_for_provider,
    negotiate,
)
from palatium_ai.infrastructure.llm.citation_mapping import (
    citations_from_response,
    citations_from_stream_chunk,
)
from palatium_ai.infrastructure.llm.litellm_model import resolve_litellm_model
from palatium_ai.infrastructure.llm.shared_transport import shared_client_session

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping

    from pydantic import BaseModel

    from palatium_ai.core.config.llm.base import LLMProviderConfig
    from palatium_ai.domain.ports.vision import VisionImageSourcePort

logger = structlog.get_logger(__name__)

_UNSUPPORTED_MARKERS = ("not support", "unsupported", "unrecognized", "unknown parameter", "invalid parameter")
_FORMAT_MARKERS = ("response_format", "json_schema", "strict")


def is_structured_output_unsupported(exc: BaseException) -> bool:
    """True only for an explicit provider refusal of json_schema / strict mode.

    ``invalid_schema`` is our payload, not a missing capability — callers must
    see that error instead of falling back to ``json_object``.
    """
    message = str(exc).lower()
    if "invalid_schema" in message or "invalid schema" in message:
        return False
    mentions_format = any(token in message for token in _FORMAT_MARKERS)
    refused = any(token in message for token in _UNSUPPORTED_MARKERS)
    return mentions_format and refused


def build_provider_response_format(
    response_format: LLMResponseFormat | None,
    response_model: type[BaseModel] | None,
    response_schema: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Map the domain mode onto an OpenAI-compatible ``response_format`` payload.

    Only ``json_schema`` + ``strict`` is emitted (I9). A provider that refuses it raises
    ``StructuredOutputUnsupportedError`` and the caller decides about a text-mode fallback;
    there is no ``json_object`` middle ground to fall into.
    """
    schema = provider_schema(response_format, response_model, response_schema)
    if schema is None:
        return None
    name, json_schema = schema
    return {
        "type": "json_schema",
        "json_schema": {
            "name": name,
            # strict: True only binds when the schema actually matches the strict
            # contract (all props required, additionalProperties: false, no defaults).
            "schema": json_schema,
            "strict": True,
        },
    }


def _raise_if_unsupported(exc: Exception, *, response_format: LLMResponseFormat | None) -> None:
    if response_format == "json_schema" and is_structured_output_unsupported(exc):
        logger.warning(
            "llm.structured_output_unsupported",
            error=redact_text(str(exc)),
        )
        raise StructuredOutputUnsupportedError(redact_text(str(exc))) from exc


def _content_as_text(content: object) -> str:
    """Flatten OpenAI-style content (str | multipart) to plain text for merges."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [str(part.get("text") or "") for part in content if isinstance(part, dict) and part.get("type") == "text"]
        return "\n\n".join(p for p in parts if p)
    return str(content or "")


def _coalesce_leading_system_messages(
    messages: list[dict[str, object]],
) -> list[dict[str, object]]:
    """Merge consecutive leading ``system`` messages into one.

    CMD2 assembly emits stable/context/volatile as separate system turns for
    Anthropic-style prefix cache. OpenAI-compatible corporate gateways (Qwen)
    reject any system message that is not index 0 with
    «System message must be at the beginning» — collapsing the leading run keeps
    the tier text while satisfying that contract.
    """
    if len(messages) < 2:
        return messages
    leading: list[dict[str, object]] = []
    idx = 0
    while idx < len(messages) and messages[idx].get("role") == "system":
        leading.append(messages[idx])
        idx += 1
    if len(leading) <= 1:
        return messages
    merged_text = "\n\n".join(text for text in (_content_as_text(m.get("content")) for m in leading) if text.strip())
    # Drop structured cache_control: coalesced body is for OpenAI-compat endpoints
    # that already rejected multi-system; Anthropic cache is irrelevant there.
    return [{"role": "system", "content": merged_text}, *messages[idx:]]


def _supports_native_document_blocks(provider: str) -> bool:
    """Anthropic document content blocks; OpenAI-compat gateways reject ``type=document``."""
    return provider.strip().lower() == "anthropic"


def _to_litellm_messages(
    messages: list[ChatMessage],
    *,
    image_urls: dict[UUID, str] | None = None,
    provider: str = "",
) -> list[dict[str, object]]:
    """Map domain messages; attach Anthropic-style cache_control on system prefixes.

    ``image_urls`` carries already-resolved data URLs for the turn's image parts. A
    part without a resolved URL is a hard error, never a silently text-only message:
    the model would answer "the picture is empty" and sound certain about it (ADR 0007).

    Document parts stay native Anthropic citeable blocks only when ``provider`` is
    anthropic; otherwise they become plain ``text`` parts so OpenAI-compatible
    gateways (gateway / qwen / openai) do not 400 on ``type=document``.
    """
    resolved = image_urls or {}
    native_docs = _supports_native_document_blocks(provider)
    out: list[dict[str, object]] = []
    for message in messages:
        images = [_image_url_part(part, resolved) for part in message.image_parts]
        documents = [_document_content_part(part, native_document=native_docs) for part in message.document_parts]
        media = [*documents, *images]
        if message.cache_control is not None and message.role == "system":
            out.append(
                {
                    "role": message.role,
                    "content": [
                        {
                            "type": "text",
                            "text": message.content,
                            "cache_control": {"type": message.cache_control},
                        }
                    ],
                }
            )
        elif media:
            out.append(
                {
                    "role": message.role,
                    "content": [{"type": "text", "text": message.content}, *media],
                }
            )
        else:
            out.append({"role": message.role, "content": message.content})
    return _coalesce_leading_system_messages(out)


def _image_url_part(part: ImagePart, resolved: dict[UUID, str]) -> dict[str, object]:
    """One OpenAI-compatible image part from a resolved data URL."""
    url = resolved.get(part.attachment_id)
    if not url:
        raise VisionUnsupportedError(
            f"no vision image source resolved attachment {part.attachment_id}",
        )
    return {"type": "image_url", "image_url": {"url": url}}


def _document_content_part(part: DocumentPart, *, native_document: bool) -> dict[str, object]:
    """Map an admitted document body for the provider wire format.

    Anthropic: citeable ``document`` block (``title`` = citation chip; W3a).
    OpenAI-compat: plain ``text`` part — corporate gateways reject ``type=document``.
    Body is already admitted ``safe_text``, never the fence wrapper.
    """
    if native_document:
        return {
            "type": "document",
            "source": {"type": "text", "media_type": "text/plain", "data": part.text},
            "title": part.title,
            "citations": {"enabled": True},
        }
    title = (part.title or "").strip()
    body = part.text
    return {"type": "text", "text": f"[{title}]\n{body}" if title else body}


def _data_url(data: bytes, *, mime_type: str) -> str:
    """Inline data URL: no second upload round-trip and no attacker-controlled URL."""
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


def _parse_usage(usage_obj: object | None) -> LLMUsage:
    if usage_obj is None:
        return LLMUsage()
    if isinstance(usage_obj, dict):
        prompt = usage_obj.get("prompt_tokens", 0)
        completion = usage_obj.get("completion_tokens", 0)
        total = usage_obj.get("total_tokens", 0)
        details = usage_obj.get("prompt_tokens_details")
        cache_read = usage_obj.get("cache_read_input_tokens", 0)
        cache_write = usage_obj.get("cache_creation_input_tokens", 0)
    else:
        prompt = getattr(usage_obj, "prompt_tokens", 0)
        completion = getattr(usage_obj, "completion_tokens", 0)
        total = getattr(usage_obj, "total_tokens", 0)
        details = getattr(usage_obj, "prompt_tokens_details", None)
        cache_read = getattr(usage_obj, "cache_read_input_tokens", 0)
        cache_write = getattr(usage_obj, "cache_creation_input_tokens", 0)
    prompt_tokens = prompt if isinstance(prompt, int) else 0
    completion_tokens = completion if isinstance(completion, int) else 0
    total_tokens = total if isinstance(total, int) else 0
    if total_tokens <= 0:
        total_tokens = prompt_tokens + completion_tokens
    cache_read_tokens = _coerce_nonneg_int(cache_read)
    cache_write_tokens = _coerce_nonneg_int(cache_write)
    # OpenAI-compatible: prompt_tokens_details.cached_tokens
    if cache_read_tokens == 0 and details is not None:
        if isinstance(details, dict):
            cache_read_tokens = _coerce_nonneg_int(details.get("cached_tokens", 0))
        else:
            cache_read_tokens = _coerce_nonneg_int(getattr(details, "cached_tokens", 0))
    return LLMUsage(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        cache_read_tokens=cache_read_tokens,
        cache_write_tokens=cache_write_tokens,
    )


def _coerce_nonneg_int(raw: object) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        return 0
    return max(0, raw)


def _coerce_cost_usd(raw: object) -> float | None:
    """Normalize a numeric cost; reject bool/NaN/negative."""
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return None
    cost = float(raw)
    if not math.isfinite(cost) or cost < 0.0:
        return None
    return cost


def _parse_response_cost(response: object) -> float | None:
    """Provider-reported USD cost for the call, or None when none was reported.

    LiteLLM surfaces the gateway's ``x-litellm-response-cost`` through ``_hidden_params``.
    Fallback: ``litellm.completion_cost`` after tier registration (Phase 3). Absent,
    non-numeric or negative values mean "not reported" — never invent a rate (050).
    """
    hidden = getattr(response, "_hidden_params", None)
    from_hidden = _coerce_cost_usd(hidden.get("response_cost")) if isinstance(hidden, dict) else None
    if from_hidden is not None and from_hidden > 0.0:
        return from_hidden

    try:
        import litellm

        computed = litellm.completion_cost(completion_response=response)
    except Exception as exc:  # noqa: BLE001  # cost is best-effort telemetry; the LLM call must not fail (040)
        # Cost is best-effort telemetry: a missing price card must never fail the LLM
        # call. LiteLLM raises ModelNotMappedError for gateway tier aliases that are
        # absent from its table — the gateway is the only component that can price
        # them, so an unreported cost stays None (never invent a rate, 050).
        logger.debug(
            "llm.cost.compute_failed",
            reason="model_not_in_price_table",
            detail=redact_text(str(exc)),
        )
        return from_hidden
    from_table = _coerce_cost_usd(computed)
    if from_table is not None and from_table > 0.0:
        return from_table
    return from_hidden if from_hidden is not None else from_table


def _parse_completion(response: object) -> LLMCompletion:
    content = ""
    finish_reason: str | None = None
    model = ""

    choices = getattr(response, "choices", None)
    if isinstance(choices, list) and choices:
        first_choice = choices[0]
        message = getattr(first_choice, "message", None)
        if message is not None:
            raw_content = getattr(message, "content", None)
            if isinstance(raw_content, str):
                content = raw_content
        raw_finish = getattr(first_choice, "finish_reason", None)
        if isinstance(raw_finish, str):
            finish_reason = raw_finish

    raw_model = getattr(response, "model", None)
    if isinstance(raw_model, str):
        model = raw_model

    usage = _parse_usage(getattr(response, "usage", None))
    return LLMCompletion(
        content=content,
        model=model,
        usage=usage,
        finish_reason=finish_reason,
        cost_usd=_parse_response_cost(response),
        citations=citations_from_response(response),
    )


def _parse_stream_delta(chunk: object) -> LLMStreamDelta:
    content = ""
    finish_reason: str | None = None
    model: str | None = None

    choices = getattr(chunk, "choices", None)
    if isinstance(choices, list) and choices:
        first_choice = choices[0]
        delta = getattr(first_choice, "delta", None)
        if delta is not None:
            raw_content = getattr(delta, "content", None)
            if isinstance(raw_content, str):
                content = raw_content
        raw_finish = getattr(first_choice, "finish_reason", None)
        if isinstance(raw_finish, str):
            finish_reason = raw_finish

    raw_model = getattr(chunk, "model", None)
    if isinstance(raw_model, str) and raw_model.strip():
        model = raw_model.strip()

    usage_raw = getattr(chunk, "usage", None)
    usage = _parse_usage(usage_raw) if usage_raw is not None else None
    # Final usage chunk often has empty choices; treat zeroed usage as absent.
    if usage is not None and usage.prompt_tokens == 0 and usage.completion_tokens == 0:
        usage = None

    return LLMStreamDelta(
        content=content,
        finish_reason=finish_reason,
        usage=usage,
        cost_usd=_parse_response_cost(chunk),
        model=model,
        citations=citations_from_stream_chunk(chunk),
    )


class LiteLLMAdapter:
    """Реализация LLMPort через LiteLLM для любого LLMProviderConfig."""

    def __init__(
        self,
        config: LLMProviderConfig,
        *,
        vision_model: str | None = None,
        image_source: VisionImageSourcePort | None = None,
    ) -> None:
        self._config = config
        self._api_key = config.get_api_key()
        self._base_url = config.get_base_url()
        self._default_model = config.get_default_model()
        self._provider = config.provider_name
        self._timeout_seconds = config.get_timeout_seconds()
        # ADR 0007: the vision alias is provider-level config, not an agent tier — an
        # image call must not inherit ``tier-small`` from the calling agent.
        self._vision_model = (vision_model or "").strip() or None
        self._image_source = image_source

    @property
    def resolved_model(self) -> str:
        """Alias this adapter sends when the caller passes no ``model`` (SPEC-006 §1).

        Вычисляется один раз здесь, а не на месте лога: ``resolve_litellm_model`` — та же
        функция, что строит ``params["model"]``, поэтому лог и фактический запрос не могут
        разойтись (040: «никогда потом»).
        """
        return resolve_litellm_model(
            provider=self._provider,
            model=self._default_model,
            base_url=self._base_url,
        )

    async def _vision_image_urls(self, messages: list[ChatMessage]) -> dict[UUID, str] | None:
        """Resolve image parts into data URLs; ``None`` when the call carries no images.

        Every refusal is typed and happens before the provider call: an unconfigured
        alias, a missing source, or a blob that fails storage checks (020, ADR 0007).
        """
        parts = [part for message in messages for part in message.image_parts]
        if not parts:
            return None
        if self._vision_model is None:
            raise VisionUnsupportedError("LLM_VISION_MODEL is not configured")
        if self._image_source is None:
            raise VisionUnsupportedError("vision image source is not wired")

        urls: dict[UUID, str] = {}
        total_bytes = 0
        for part in parts:
            data = await self._image_source.read(part.attachment_id, expected_mime=part.mime)
            urls[part.attachment_id] = _data_url(data, mime_type=part.mime)
            total_bytes += len(data)
        # Counts and sizes only: the payload itself must never reach a log (020).
        logger.debug(
            "LLM vision request",
            provider=self._provider,
            images=len(parts),
            image_bytes=total_bytes,
        )
        return urls

    def _build_params(
        self,
        *,
        model: str | None,
        temperature: float | None,
        max_tokens: int | None,
        response_format: LLMResponseFormat | None,
        response_model: type[BaseModel] | None = None,
        response_schema: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
        reasoning_effort: str | None = None,
        verbosity: str | None = None,
    ) -> dict[str, Any]:
        """Shared LiteLLM kwargs (``stream`` passed as a Literal at the call site)."""
        resolved_model = resolve_litellm_model(
            provider=self._provider,
            model=model or self._default_model,
            base_url=self._base_url,
        )
        # Vendor boundary: LiteLLM's acompletion kwargs are typed per-arg; dict[str, Any]
        # is the supported unpack form (dict[str, object] fails reportArgumentType).
        params: dict[str, Any] = {
            "model": resolved_model,
            "api_key": self._api_key,
            "api_base": self._base_url,
        }
        # A shared session is what keeps LiteLLM from opening (and leaking) one aiohttp
        # session per request; the loop-scoped registry lives in shared_transport.
        params["shared_session"] = shared_client_session()
        # Per-call dynamic timeout wins over provider default (Phase 4).
        effective_timeout = timeout_seconds if timeout_seconds is not None else self._timeout_seconds
        if effective_timeout is not None:
            params["timeout"] = effective_timeout
        if temperature is not None:
            params["temperature"] = temperature
        if max_tokens is not None:
            params["max_tokens"] = max_tokens
        # 2026 dials: both gated by model capability facts, and a dropped axis is reported
        # once per turn (SPEC-006 §6) instead of once per call — 107 identical lines hid
        # the real problems and made «модель плоха» indistinguishable from «ось отброшена».
        caps = caps_for_provider(self._provider, resolved_model)
        requested = LLMParams(reasoning_effort=reasoning_effort, verbosity=verbosity)
        applied, dropped = negotiate(caps, requested)
        if applied.reasoning_effort is not None:
            params["reasoning_effort"] = applied.reasoning_effort
        if applied.verbosity is not None:
            params["verbosity"] = applied.verbosity
        report_negotiation(
            provider=self._provider,
            model=resolved_model,
            # Both payloads come from the one owner of the decision, so the log cannot
            # disagree with what was sent (C5: requested vs applied in one event).
            requested={
                AXIS_REASONING_EFFORT: requested.reasoning_effort,
                AXIS_VERBOSITY: requested.verbosity,
            },
            applied={
                AXIS_REASONING_EFFORT: applied.reasoning_effort,
                AXIS_VERBOSITY: applied.verbosity,
            },
            dropped=dropped,
            reason="unsupported_by_provider",
        )
        payload = build_provider_response_format(response_format, response_model, response_schema)
        if payload is not None:
            params["response_format"] = payload
        return params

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
        reasoning_effort: str | None = None,
        verbosity: str | None = None,
    ) -> LLMCompletion:
        """Выполняет синхронную генерацию текста (или vision-вызов при image_parts)."""
        image_urls = await self._vision_image_urls(messages)
        params = self._build_params(
            model=self._vision_model if image_urls else model,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
            response_model=response_model,
            response_schema=response_schema,
            timeout_seconds=timeout_seconds,
            reasoning_effort=reasoning_effort,
            verbosity=verbosity,
        )
        params["messages"] = _to_litellm_messages(
            messages,
            image_urls=image_urls,
            provider=self._provider,
        )
        logger.debug(
            "LLM request",
            provider=self._provider,
            messages_count=len(messages),
            model=params["model"],
            response_format=response_format or "text",
        )
        try:
            # stream=False as Literal selects the non-streaming overload.
            response = await acompletion(**params, stream=False)
            completion = _parse_completion(response)
            logger.debug("LLM response received", provider=self._provider, model=completion.model)
            return completion
        except Exception as exc:
            _raise_if_unsupported(exc, response_format=response_format)
            logger.error(
                "LLM request failed",
                provider=self._provider,
                error=redact_text(str(exc)),
                exc_info=True,
            )
            raise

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
        reasoning_effort: str | None = None,
        verbosity: str | None = None,
    ) -> AsyncIterator[LLMStreamDelta]:
        """Возвращает поток частичных ответов (vision-вызов при image_parts)."""
        from time import perf_counter

        from palatium_ai.core.observability.metrics import agent_metrics

        image_urls = await self._vision_image_urls(messages)
        params = self._build_params(
            model=self._vision_model if image_urls else model,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
            response_model=response_model,
            response_schema=response_schema,
            timeout_seconds=timeout_seconds,
            reasoning_effort=reasoning_effort,
            verbosity=verbosity,
        )
        # OpenAI-compatible: last chunk carries usage (and LiteLLM may attach cost).
        params["stream_options"] = {"include_usage": True}
        params["messages"] = _to_litellm_messages(
            messages,
            image_urls=image_urls,
            provider=self._provider,
        )
        started = perf_counter()
        first_token = True
        # stream=True as Literal selects CustomStreamWrapper; cast keeps async-for typed
        # when the checker still widens the union return.
        try:
            raw_stream = await acompletion(**params, stream=True)
        except Exception as exc:
            _raise_if_unsupported(exc, response_format=response_format)
            raise
        stream = cast("AsyncIterator[object]", raw_stream)
        async for chunk in stream:
            delta = _parse_stream_delta(chunk)
            if first_token and delta.content:
                agent_metrics.record_llm_ttft(perf_counter() - started)
                first_token = False
            yield delta
