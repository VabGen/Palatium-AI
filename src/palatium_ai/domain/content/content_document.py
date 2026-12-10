# src/palatium_ai/domain/content/content_document.py

"""Typed user-facing content document (structured UI contract, no markdown fallback)."""

from __future__ import annotations

from typing import Annotated, Literal, get_args
from urllib.parse import urlparse

from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema  # noqa: TC002 - pydantic evaluates model annotations at runtime

from palatium_ai.domain.content.citations.models import CitationRef
from palatium_ai.domain.content.code_text import normalize_code_content, sanitize_code_filename

IconToken = Literal[
    "calendar",
    "mail",
    "search",
    "document",
    "warning",
    "success",
    "danger",
    "info",
    "user",
    "users",
    "clock",
    "chart",
    "shield",
    "check",
    "x",
    "link",
    "edit",
    "settings",
    # Curated expansion for answer chrome (kimi-answer-formatting F1) —
    # subset of kimi-widget icons, not the full 105-asset library.
    "folder",
    "task",
    "list",
    "tag",
    "bookmark",
    "history",
    "notification",
    "upload",
    "download",
    "locate",
    "histogram",
    "question",
    "translate",
    "code",
    "image",
    "share",
    "pin",
    "completed",
]

# Closed allow-list for Formatter <icon name="…"/> tokens (emoji forbidden).
ICON_NAMES: tuple[str, ...] = get_args(IconToken)
ICON_NAME_SET: frozenset[str] = frozenset(ICON_NAMES)

#: Legacy nesting marker for list rows written before ``ListItem.level`` existed.
#: Producers now set ``level``; readers still strip this prefix so persisted turns
#: and GFM indent encoding stay readable (decoded by UI + ``plain_text``).
NESTED_ITEM_PREFIX = "· "
#: Max nesting depth for list rows (0 = root). Closed ceiling keeps the UI layout
#: finite — deeper indent collapses to this level rather than inventing a tree type.
LIST_LEVEL_MAX = 2

CalloutTone = Literal["info", "success", "warning", "danger"]
ListStyle = Literal["ordered", "unordered"]
ChartKind = Literal["bar", "line", "pie"]
StepStatus = Literal["pending", "active", "done", "blocked"]
ActionKind = Literal["approve", "reject", "confirm", "dismiss", "custom", "format"]
ActionStyle = Literal["primary", "secondary", "danger"]
#: How the UI presents a choice option: one click vs toggle-then-confirm (file multi-select).
ActionSelectionMode = Literal["single", "multiple"]
HeadingLevel = Literal[1, 2, 3]
# How the document expects human participation (server turns this into HITL cards).
DocumentInteraction = Literal["none", "choice", "confirm"]
# Semantic class of the answer (UI skin / analytics hint; core does not branch on it).
#: ``answer`` is the neutral default for an ordinary reply: it classifies nothing and
#: therefore carries no lead icon (``response`` is a reply to a letter, not a default).
DocumentKind = Literal[
    "answer",
    "analysis",
    "recommendation",
    "response",
    "letter",
    "memo",
    "guide",
    "report",
    "faq",
]
# Register of the prose — how ceremonial the user-facing text should read.
FormalityLevel = Literal["casual", "neutral", "formal", "official"]
# How much text the answer is allowed to spend. Server-derived, never a model claim:
# the formatter fills the field after validation (``AlignFormatterMeta``), so a document
# cannot declare itself "minimal" and then write five sections. Defaults keep every
# persisted/legacy document valid without a ``schema_version`` bump.
VerbosityBudget = Literal["minimal", "standard", "detailed"]
# Who vouches for the body. Server-assigned from the turn's measurement (did retrieval
# back this answer?), never a model claim: the same rule that keeps ``verbosity_budget``
# and ``citations`` out of the provider schema. ``unverified`` means the turn *claimed*
# an answer without measured support — the boundary renders the catalog notice and the
# model never authors it (ADR 0022).
#
# ``not_applicable`` is the third, honest state: a greeting / identity / social turn (or
# an explicit refusal) never had a source to verify, so labelling it ``unverified`` would
# blame the answer for a check that does not apply to it. It is the default because a
# document that carries no measurement must not claim ``verified`` either.
ProvenanceState = Literal["verified", "unverified", "not_applicable"]
# Did the turn answer from an explicit policy assumption (``default_with_mark``)? A
# separate axis from provenance: a turn can be verified *and* based on an assumption,
# or unverified without one. Server-assigned from ``UncertaintyPolicy``; the model
# never sees it and never authors the notice (ADR 0023, I21).
AssumptionState = Literal["none", "assumed"]
# Why the turn proceeded on an assumption — a *closed* set of machine codes, one per
# policy path that produces ``default_with_mark`` (ADR 0023). The value is a catalog key
# suffix, not prose: the renderer owns the sentence, so a model-authored reason can never
# become user-facing copy (I21). A new code is a contract change: it needs its line in
# every locale and the parity test.
AssumptionBasis = Literal[
    "optional_retrieval_empty",
    "grounding_none_empty",
    "clarify_demoted_unjustified",
]
# Opaque widget id for UI registry — not a product allow-list.
_WIDGET_KIND_PATTERN = r"^[a-z][a-z0-9_]{0,62}$"


class HeadingBlock(BaseModel):
    """Section title."""

    model_config = {"frozen": True}

    type: Literal["heading"] = "heading"
    level: HeadingLevel = 2
    text: str = Field(min_length=1, max_length=500)
    icon: IconToken | None = None


class ParagraphBlock(BaseModel):
    """Body paragraph (plain text; UI applies typography)."""

    model_config = {"frozen": True}

    type: Literal["paragraph"] = "paragraph"
    text: str = Field(min_length=1, max_length=8000)
    icon: IconToken | None = None


class ListItem(BaseModel):
    """Single list row."""

    model_config = {"frozen": True}

    text: str = Field(min_length=1, max_length=2000)
    icon: IconToken | None = None
    emphasis: str | None = Field(default=None, max_length=200)
    #: Nesting depth (0 = root). Default keeps every legacy / schema_first payload valid
    #: without a ``schema_version`` bump; producers must not encode depth in ``text``.
    level: int = Field(default=0, ge=0, le=LIST_LEVEL_MAX)


class ListBlock(BaseModel):
    """Ordered or unordered list."""

    model_config = {"frozen": True}

    type: Literal["list"] = "list"
    style: ListStyle = "unordered"
    items: tuple[ListItem, ...] = Field(min_length=1)


class TableBlock(BaseModel):
    """Tabular data; row cell count must match columns (validated below)."""

    model_config = {"frozen": True}

    type: Literal["table"] = "table"
    columns: tuple[str, ...] = Field(min_length=1, max_length=20)
    rows: tuple[tuple[str, ...], ...] = Field(min_length=1)


class CalloutBlock(BaseModel):
    """Highlighted notice."""

    model_config = {"frozen": True}

    type: Literal["callout"] = "callout"
    tone: CalloutTone = "info"
    title: str | None = Field(default=None, max_length=200)
    body: str = Field(min_length=1, max_length=4000)
    icon: IconToken | None = None


class CodeBlock(BaseModel):
    """Code fence for client syntax highlighting."""

    model_config = {"frozen": True}

    type: Literal["code"] = "code"
    language: str = Field(default="text", min_length=1, max_length=40)
    content: str = Field(min_length=1, max_length=50_000)
    #: Optional basename (``app.py``). Additive default — no ``schema_version`` bump.
    filename: str | None = Field(default=None, max_length=255)

    @field_validator("filename")
    @classmethod
    def _basename_only(cls, value: str | None) -> str | None:
        return sanitize_code_filename(value)

    @field_validator("content")
    @classmethod
    def _verbatim_source(cls, value: str, info: ValidationInfo) -> str:
        """Entity repair + restore collapsed newlines for readable source (E2E-05).

        Whitespace-only content is a schema mismatch (W10.1 P0.1a): an empty fence
        must fail closed, not render as a blank code chrome.
        """
        if not value.strip():
            msg = "code.content must be non-empty after strip"
            raise ValueError(msg)
        language = "text"
        raw_lang = info.data.get("language") if info.data else None
        if isinstance(raw_lang, str) and raw_lang.strip():
            language = raw_lang
        return normalize_code_content(value, language=language)


class FormulaBlock(BaseModel):
    """Math formula (KaTeX / MathJax on client)."""

    model_config = {"frozen": True}

    type: Literal["formula"] = "formula"
    latex: str = Field(min_length=1, max_length=4000)


class KeyValueItem(BaseModel):
    """Label/value pair."""

    model_config = {"frozen": True}

    label: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=2000)
    icon: IconToken | None = None


class KeyValueBlock(BaseModel):
    """Definition / metadata panel."""

    model_config = {"frozen": True}

    type: Literal["kv"] = "kv"
    items: tuple[KeyValueItem, ...] = Field(min_length=1)


class StepItem(BaseModel):
    """One step in a process timeline."""

    model_config = {"frozen": True}

    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=2000)
    #: Absent = no process state is known, NOT "pending". The UI draws a status
    #: marker only for a real state; a default here would assert "nothing started"
    #: about a document that never had a process (e.g. an enumerated list of
    #: components), and every row would show the same "pending" glyph.
    status: StepStatus | None = None
    icon: IconToken | None = None


class StepsBlock(BaseModel):
    """Multi-step process."""

    model_config = {"frozen": True}

    type: Literal["steps"] = "steps"
    items: tuple[StepItem, ...] = Field(min_length=1)


class ChartSeries(BaseModel):
    """Named numeric series for charts."""

    model_config = {"frozen": True}

    name: str = Field(min_length=1, max_length=100)
    values: tuple[float, ...] = Field(min_length=1)


class ChartBlock(BaseModel):
    """Typed chart spec — client renders; no image blobs."""

    model_config = {"frozen": True}

    type: Literal["chart"] = "chart"
    kind: ChartKind = "bar"
    labels: tuple[str, ...] = Field(min_length=1)
    series: tuple[ChartSeries, ...] = Field(min_length=1)
    title: str | None = Field(default=None, max_length=200)


class DividerBlock(BaseModel):
    """Visual separator."""

    model_config = {"frozen": True}

    type: Literal["divider"] = "divider"


class WidgetBlock(BaseModel):
    """Opaque external embed; UI/adapters resolve `kind`, core does not hardcode products."""

    model_config = {"frozen": True}

    type: Literal["widget"] = "widget"
    kind: str = Field(min_length=1, max_length=64, pattern=_WIDGET_KIND_PATTERN)
    ref_id: str = Field(min_length=1, max_length=200)
    title: str | None = Field(default=None, max_length=200)
    href: str | None = Field(default=None, max_length=2000)

    @field_validator("href")
    @classmethod
    def _http_https_href(cls, value: str | None) -> str | None:
        """Reject javascript:/data:/relative URLs — only absolute http(s)."""
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            return None
        parsed = urlparse(stripped)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("widget href must be an absolute http(s) URL")
        return stripped


ContentBlock = Annotated[
    HeadingBlock
    | ParagraphBlock
    | ListBlock
    | TableBlock
    | CalloutBlock
    | CodeBlock
    | FormulaBlock
    | KeyValueBlock
    | StepsBlock
    | ChartBlock
    | DividerBlock
    | WidgetBlock,
    Field(discriminator="type"),
]


class ActionSpec(BaseModel):
    """Clickable action / HITL choice (rendered as a card in UI)."""

    model_config = {"frozen": True}

    action_id: str = Field(min_length=1, max_length=120)
    label: str = Field(min_length=1, max_length=200)
    kind: ActionKind = "custom"
    style: ActionStyle = "secondary"
    icon: IconToken | None = None
    requires_confirmation: bool = False
    risk_score: float = Field(default=0.0, ge=0.0, le=1.0)
    selection_mode: ActionSelectionMode = "single"


class DocumentMeta(BaseModel):
    """Non-visual metadata for clients and audit."""

    model_config = {"frozen": True}

    confidence: float = Field(ge=0.0, le=1.0)
    requires_review: bool = False
    source_refs: tuple[str, ...] = ()
    # none = informational; choice/confirm → server mints clickable HITL cards from actions.
    interaction: DocumentInteraction = "none"
    # Semantic hints — defaults keep every existing (legacy) document valid (Phase 1).
    kind: DocumentKind = "analysis"
    formality: FormalityLevel = "neutral"
    # Length axis of the turn (W7). ``SkipJsonSchema`` for the same reason as
    # ``citations``: this value is the server's decision from the transformation axis,
    # not a field the model may pick — under a strict provider schema a listed field
    # becomes *required*, and the model would have to invent a budget it does not own.
    verbosity_budget: SkipJsonSchema[VerbosityBudget] = "standard"
    # Provider citation anchors (W3b). ``SkipJsonSchema`` is load-bearing: the whole
    # ``ContentDocument`` becomes the provider's strict output schema, and a field
    # listed there is *required* — the model would have to invent offsets it does not
    # have. Anchors come from provider annotations, so the agent attaches them after
    # validation; the field is part of the wire contract to the client, not to the LLM.
    citations: SkipJsonSchema[tuple[CitationRef, ...]] = ()
    # Provenance is a measurement, not a sentence (ADR 0022). ``SkipJsonSchema`` keeps the
    # model out of it for the same reason as ``citations``: a listed field becomes required
    # and the model would have to declare its own trustworthiness. The Formatter boundary
    # writes it together with the notice block it renders, so the two cannot disagree.
    provenance: SkipJsonSchema[ProvenanceState] = "not_applicable"
    # Assumption is the second trust axis (ADR 0023): the answer proceeds on a policy
    # assumption. Same rule — server-assigned, outside the provider schema, rendered by
    # the boundary as a catalog callout together with ``provenance``.
    assumption: SkipJsonSchema[AssumptionState] = "none"
    # Why the assumption was made, as a closed code (ADR 0023). Same ``SkipJsonSchema``
    # rule: a generated field would be required in the strict provider schema, and the
    # model would author the reason for its own disclaimer. The renderer maps the code to
    # a catalog line; an unmapped code renders the guarantee alone.
    assumption_basis: SkipJsonSchema[AssumptionBasis | None] = None


class ContentDocument(BaseModel):
    """Canonical user-facing answer — structured blocks only."""

    model_config = {"frozen": True}

    schema_version: Literal[1] = 1
    locale: str = Field(min_length=2, max_length=16, pattern=r"^[a-z]{2,3}(-[A-Z]{2})?$")
    title: str | None = Field(default=None, max_length=300)
    # Empty is a legitimate (honest) state: a failed/empty generation must not be
    # faked with a whitespace paragraph. Consumers iterate `blocks` (no ^[0] access).
    blocks: tuple[ContentBlock, ...] = Field(default_factory=tuple)
    actions: tuple[ActionSpec, ...] = ()
    meta: DocumentMeta

    def preview_text(self, limit: int = 200) -> str:
        """Short plain preview for session lists (derived, not a fallback channel)."""
        if self.title:
            return self.title[:limit]
        for block in self.blocks:
            if isinstance(block, HeadingBlock | ParagraphBlock):
                return block.text[:limit]
            if isinstance(block, CalloutBlock):
                return (block.title or block.body)[:limit]
            if isinstance(block, ListBlock) and block.items:
                return block.items[0].text[:limit]
            if isinstance(block, StepsBlock) and block.items:
                return block.items[0].title[:limit]
        if not self.blocks:
            return ""
        return self.blocks[0].type[:limit]

    def plain_text(self, limit: int = 4000) -> str:
        """Flatten blocks for dialog transcript / Contextualizer (not UI).

        The flattening is lossless on *meaning*: a section keeps its ``#`` marker and a
        list row keeps its label (``Покупатель: вносит деньги…``). Dropping either made
        the transcript claim a structure the person never saw — «Поставка: …» read as
        «осуществляется партиями», and a headed answer read as a bare fragment run, so
        the next turn (and every acceptance measurement over ``plain_text``) judged a
        document by a text it does not have.
        """
        parts: list[str] = []
        if self.title:
            parts.append(self.title)
        for block in self.blocks:
            parts.extend(_block_plain_lines(block))
        text = "\n".join(part for part in parts if part.strip())
        if not text:
            return self.title or "(empty)"
        if len(text) > limit:
            return f"{text[: limit - 1]}…"
        return text

    @model_validator(mode="after")
    def _validate_structured_shapes(self) -> ContentDocument:
        """Enforce table/chart shape on every validate path (not only parse_*)."""
        for block in self.blocks:
            validate_content_block(block)
        return self


def _block_plain_lines(block: ContentBlock) -> list[str]:
    """Convert one content block into plain transcript lines."""
    match block:
        case HeadingBlock(text=text, level=level):
            return [f"{'#' * level} {text}"]
        case ParagraphBlock(text=text):
            return [text]
        case CalloutBlock(title=title, body=body):
            return [*([title] if title else []), body]
        case CodeBlock(content=content):
            return [content]
        case FormulaBlock(latex=latex):
            return [latex]
        case WidgetBlock(title=title, kind=kind):
            return [title or kind]
        case DividerBlock():
            return []
        case _:
            return _structured_block_plain_lines(block)


def _structured_block_plain_lines(block: ContentBlock) -> list[str]:
    """Flatten list/table/steps/kv/chart blocks."""
    match block:
        case ListBlock(items=items):
            return [_plain_list_line(item) for item in items]
        case StepsBlock(items=items):
            return [f"• {item.title} — {item.body}" for item in items]
        case KeyValueBlock(items=items):
            return [f"{item.label}: {item.value}" for item in items]
        case TableBlock(columns=columns, rows=rows):
            return [" | ".join(columns), *(" | ".join(row) for row in rows)]
        case ChartBlock(title=title, labels=labels):
            return [f"{title or 'chart'}: {', '.join(labels)}"]
        case _:
            return []


def _plain_list_line(item: ListItem) -> str:
    """One transcript line per list item: bullet at the root, indent for nested rows.

    ``emphasis`` is the row's label (what the document renders bold). Leaving it out
    published «• вносит деньги на счёт.» for «**Покупатель:** вносит деньги…» — the
    sentence loses its subject and the transcript stops being the answer.
    """
    text, level = normalize_list_item_nesting(item.text, item.level)
    emphasis = (item.emphasis or "").strip()
    body = f"{emphasis}: {text}" if emphasis else text
    if level > 0:
        return f"{'  ' * level}· {body}"
    return f"• {body}"


def normalize_list_item_nesting(text: str, level: int = 0) -> tuple[str, int]:
    """Decode legacy ``NESTED_ITEM_PREFIX`` into ``level``; never leave both encodings."""
    cleaned = text
    resolved = max(0, min(int(level), LIST_LEVEL_MAX))
    while cleaned.startswith(NESTED_ITEM_PREFIX):
        cleaned = cleaned[len(NESTED_ITEM_PREFIX) :]
        resolved = min(LIST_LEVEL_MAX, max(resolved, 1))
    return cleaned, resolved


def normalize_document_list_nesting(document: ContentDocument) -> ContentDocument:
    """Lift legacy text-prefix nesting onto ``ListItem.level`` for every list block."""
    changed = False
    blocks: list[ContentBlock] = []
    for block in document.blocks:
        if not isinstance(block, ListBlock):
            blocks.append(block)
            continue
        items: list[ListItem] = []
        list_changed = False
        for item in block.items:
            text, level = normalize_list_item_nesting(item.text, item.level)
            if text != item.text or level != item.level:
                list_changed = True
                items.append(item.model_copy(update={"text": text, "level": level}))
            else:
                items.append(item)
        if list_changed:
            changed = True
            blocks.append(block.model_copy(update={"items": tuple(items)}))
        else:
            blocks.append(block)
    if not changed:
        return document
    return document.model_copy(update={"blocks": tuple(blocks)})


def parse_content_document(payload: object) -> ContentDocument:
    """Validate arbitrary JSON-compatible payload into ContentDocument."""
    return ContentDocument.model_validate(payload)


def validate_content_block(block: ContentBlock) -> None:
    """Enforce invariants between fields of one block.

    These cannot be expressed in JSON Schema (which the provider enforces), so both
    the document validator and the incremental stream scanner must apply them: a
    block that passes here is safe to paint before the document is complete.
    """
    if isinstance(block, TableBlock):
        width = len(block.columns)
        for row in block.rows:
            if len(row) != width:
                raise ValueError(f"table row length {len(row)} != columns length {width}")
    elif isinstance(block, ChartBlock):
        points = len(block.labels)
        for series in block.series:
            if len(series.values) != points:
                raise ValueError(f"chart series '{series.name}' length {len(series.values)} != labels {points}")
