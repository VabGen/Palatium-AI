# src/palatium_ai/domain/llm/models.py

"""Доменные модели для LLM-взаимодействия."""

from typing import Literal, Self, get_args
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from palatium_ai.domain.content.citations import CitationRef

# Provider-neutral structured output mode (maps to OpenAI-compatible response_format).
#: I9: ``json_schema`` (strict) is the only structured shape. ``json_object`` is deliberately
#: absent from this closed list — it validated nothing, so every caller re-invented repair,
#: and a member here would let a new call site choose the ungated path and still type-check.
LLMResponseFormat = Literal["text", "json_schema"]

#: How a generation stopped, as a typed axis (I9/I18). Three outcomes, three different
#: responses — never one bucket:
#:
#: * ``incomplete`` — a measured length stop: the provider did exactly what it was told at
#:   the ceiling, so the repair branch must widen the budget instead of blaming JSON mode.
#: * ``refusal`` — the model or the provider's policy layer declined. The answer does not
#:   exist, so re-asking the same prompt with the same budget gets the same refusal: it
#:   must NOT enter the repair loop (C25), and its text must never be parsed as the answer.
#: * ``complete`` — everything else (``stop``, ``end_turn``, ``tool_use``…).
#:
#: Provider spellings differ (OpenAI ``length``, Anthropic ``max_tokens``,
#: ``max_output_tokens`` on newer APIs; ``refusal`` from Anthropic, ``content_filter`` from
#: OpenAI/Azure, ``SAFETY``/``RECITATION``/… from Gemini) — one closed set each, matched once.
CompletionOutcome = Literal["complete", "incomplete", "refusal"]
_LENGTH_FINISH_REASONS: frozenset[str] = frozenset({"length", "max_tokens", "max_output_tokens"})
_REFUSAL_FINISH_REASONS: frozenset[str] = frozenset(
    {
        "refusal",  # Anthropic
        "content_filter",  # OpenAI / Azure OpenAI
        "safety",  # Gemini SAFETY
        "image_safety",  # Gemini IMAGE_SAFETY
        "recitation",  # Gemini RECITATION
        "blocklist",  # Gemini BLOCKLIST
        "prohibited_content",  # Gemini PROHIBITED_CONTENT
        "spii",  # Gemini SPII
    },
)


def completion_outcome(finish_reason: str | None) -> CompletionOutcome:
    """Classify a finish reason: a length stop, a policy refusal, or a normal stop."""
    reason = (finish_reason or "").strip().lower()
    if reason in _LENGTH_FINISH_REASONS:
        return "incomplete"
    if reason in _REFUSAL_FINISH_REASONS:
        return "refusal"
    return "complete"


#: Image formats the vision path may forward (ADR 0007). Closed on purpose: a mime the
#: model does not accept is a 400 at the provider boundary, i.e. after cost was paid.
ImageMime = Literal["image/png", "image/jpeg", "image/webp"]
VISION_IMAGE_MIMES: frozenset[str] = frozenset(get_args(ImageMime))


class ImagePart(BaseModel):
    """Reference to an image attachment; bytes stay in the blob store (ADR 0007).

    No base64 and no data URL here: the attachment pipeline already owns storage,
    size limits and the decode guard, and a second copy of the bytes in the message
    contract would leak into logs and traces (020).
    """

    model_config = {"frozen": True}

    attachment_id: UUID
    mime: ImageMime


class DocumentPart(BaseModel):
    """Citeable text attachment for provider document blocks (W3a grounding).

    ``title`` must equal the citation chip label from ``citation_refs_from_untrusted_context``
    so Anthropic ``document_title`` resolves to the same ``source_ref``. ``text`` is
    already-admitted ``safe_text`` (budgeted at turn entry) — the same coordinate space
    as ``CitationLocator`` (docs/source-citation-highlight.md).
    """

    model_config = {"frozen": True}

    attachment_id: UUID
    title: str = Field(min_length=1, max_length=255)
    text: str = Field(min_length=1, max_length=200_000)


class ChatMessage(BaseModel):
    """Сообщение в диалоге с LLM."""

    model_config = {"frozen": True}

    role: Literal["system", "user", "assistant", "tool"]
    content: str
    #: Anthropic/LiteLLM prompt-cache hint for static system prefixes (P0.3).
    cache_control: Literal["ephemeral"] | None = None
    #: Images the model should look at (ADR 0007). Additive: text-only callers are
    #: unaffected, and an adapter without vision must reject rather than drop them.
    image_parts: tuple[ImagePart, ...] = ()
    #: Citeable documents (text attachments) for provider grounding annotations.
    document_parts: tuple[DocumentPart, ...] = ()

    @model_validator(mode="after")
    def _media_only_in_user_messages(self) -> Self:
        """User turns carry the ask; system/assistant media are never legitimate.

        Allowing them would let retrieved or model-generated content smuggle an
        "instruction" image/document past the point where prompt-injection gates look (020).
        """
        if self.image_parts and self.role != "user":
            msg = "image_parts are only allowed on user messages"
            raise ValueError(msg)
        if self.document_parts and self.role != "user":
            msg = "document_parts are only allowed on user messages"
            raise ValueError(msg)
        return self


class LLMUsage(BaseModel):
    """Статистика использования токенов."""

    model_config = {"frozen": True}

    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    #: Provider prompt-cache accounting (OpenAI ``cached_tokens`` / Anthropic cache read).
    #: Zero when the gateway omits details — never invent hits (040/CMD2).
    cache_read_tokens: int = Field(default=0, ge=0)
    cache_write_tokens: int = Field(default=0, ge=0)


class LLMCompletion(BaseModel):
    """Результат синхронной генерации текста."""

    model_config = {"frozen": True}

    content: str
    model: str
    usage: LLMUsage = Field(default_factory=LLMUsage)
    finish_reason: str | None = None
    # Cost reported by the provider/gateway for this call (USD), or None when it reports none.
    # A gateway that routes opaque tier aliases (``tier-small`` → real model) is the ONLY
    # component that can price the call, so this is authoritative over any local price table.
    cost_usd: float | None = Field(default=None, ge=0.0)
    #: Citations the provider attached to ``content`` (W3a). Empty is the honest
    #: default: most providers report none, and a fabricated anchor is worse than no
    #: anchor when the user clicks it.
    citations: tuple[CitationRef, ...] = ()


class LLMStreamDelta(BaseModel):
    """Фрагмент потоковой генерации.

    Trailing chunks may carry usage/cost when the provider was asked for
    ``stream_options.include_usage`` (OpenAI-compatible / LiteLLM).
    """

    model_config = {"frozen": True}

    content: str = ""
    finish_reason: str | None = None
    usage: LLMUsage | None = None
    cost_usd: float | None = Field(default=None, ge=0.0)
    model: str | None = None
    #: Citations often arrive only on the final stream chunk (provider annotations).
    citations: tuple[CitationRef, ...] = ()
