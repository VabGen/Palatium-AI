# src/palatium_ai/domain/types/axes.py

"""Единый реестр осей и Literal-типов домена (055, 000).

Живёт вне ``domain.policies`` и ``domain.agents``: обе стороны импортируют оси
отсюда, поэтому ни одна из них не обязана тянуть пакет другой (ADR 0020, Slice 5).
``domain/policies/types.py`` остаётся реэкспортом для старых импортов.
"""

from __future__ import annotations

from typing import Literal, cast, get_args

from palatium_ai.domain.types.locale_repair import LocaleRepairOutcome

# --- Agent registry (000, 030) ---

AgentRole = Literal[
    "intent_classifier",
    "supervisor",
    "researcher",
    "critic",
    "formatter",
    "memory_keeper",
    "context_enricher",
    "text_ingestor",
    "coder",
    "analyst",
]

# Runtime tier names; abstract frontier|standard|fast mapping — Wave 3 (core/config/llm).
ModelTier = Literal["nano", "small", "mid", "frontier", "deep_reasoning"]

# --- Intent / continuity (context_enricher + intent_classifier) ---

#: ``identity_question`` is the question *about the user* («как меня зовут?»). It is a
#: task kind, not a flavour of ``knowledge_request``: the answer comes from the profile
#: store deterministically (I8), so the turn owes no retrieval and no generation.
#: Expanding the closed list is a contract change with a written reason (010/055) —
#: SPEC-004 §10 п.1, ratified in Wave 0.
#:
#: ``general_request`` (P7 step 3, owner 2026-12-07): an ask that carries its own payload
#: (pasted code, a calculation, a definition, a standalone text) and points at no source.
#: The *label* is owned by code, not by the model: ``GeneralTaskPolicy`` derives it from
#: structural facts (no upload, no thread-file bind, no doc-role mention, no «only from the
#: source» request, no declared need for the user's data) and the classifier's own label is
#: only advisory — a source signal demotes it back to ``knowledge_request``. That is why the
#: kind may exist on the wire without any prompt instruction ever having to guess it.
TaskKind = Literal[
    "capability_discovery",
    "knowledge_request",
    "general_request",
    "multi_step_workflow",
    "tool_execution",
    "response_formatting",
    "social_conversation",
    "identity_question",
    "clarification_needed",
]

UnderspecificationKind = Literal[
    "none",
    "open_text",
    "discrete_choice",
]

#: What the person is *asking for*, as a work product — orthogonal to ``TaskKind``
#: (which is the route) and to ``AnswerSource`` (which is the world). P9 C2: the task
#: class must be decided BEFORE a source is chosen, because it decides how strict
#: grounding may be (C3: field-value checking only for ``extraction``) and whether a
#: deterministic render is allowed at all (C1). A new class is a contract change.
TaskClass = Literal[
    "extraction",
    "retelling",
    "analysis",
    "legal_check",
    "comparison",
    "draft",
    "transformation",
    "edms_search",
    "conversation",
    "complaint",
    "meta_question",
    "general_task",
]
TASK_CLASS_DEFAULT: TaskClass = "general_task"
TASK_CLASSES: tuple[TaskClass, ...] = cast("tuple[TaskClass, ...]", get_args(TaskClass))

#: Below this self-reported confidence the class is not trusted for a policy branch:
#: the turn takes the safe general path (source-verified answer), never a refusal (C2).
TASK_CLASS_MIN_CONFIDENCE: float = 0.7

ContinuationKind = Literal["format", "answer", "new_topic", "clarify"]

# How a format-continuation transforms prior (orthogonal to continuation_kind).
# restructure → Formatter format_only; expand/shorten/rewrite → Researcher reason_only.
TransformationKind = Literal["none", "restructure", "expand", "shorten", "rewrite"]
TRANSFORMATION_DEFAULT: TransformationKind = "none"

# Need for external retrieval (orthogonal to task_kind). Intent classifies;
# ExecutionPlanner maps to retrieve_then_reason vs reason_only (Adaptive RAG).
GroundingMode = Literal["required", "optional", "none"]
GROUNDING_DEFAULT: GroundingMode = "optional"

# Whether the ask operates on a file already bound to this dialog thread
# (re-read from storage) instead of one fenced into the current turn.
# Intent *suggests* the value; Continuity evidence-gates it (named match via
# FileReferencePolicy, or explicit attachment_scope single/all). Bare Intent
# ``thread_file``+``auto`` is demoted so dialog prior wins (055). ExecutionPlanner
# maps kept ``thread_file`` to ``platform.read_attachment``; identity is never LLM.
FileReferenceKind = Literal["none", "thread_file"]
FILE_REFERENCE_DEFAULT: FileReferenceKind = "none"

#: Which *world* supplies the answer (ADR 0032 / SPEC-008). Orthogonal to
#: ``file_reference`` (storage re-read identity inside ``thread_attachments``),
#: ``grounding`` (need retrieve?), and ``attachment_focus`` (keep this-turn fence?).
#: Continuity+AnswerSourcePolicy own the value (W1+); Intent may hint later.
#: Closed set (010): a new source is a contract change, not a prompt tweak.
AnswerSource = Literal[
    "none",
    "thread_attachments",
    "edms_corpus",
    "knowledge_corpus",
    "dialog_transcript",
    "memory_facts",
]
ANSWER_SOURCE_DEFAULT: AnswerSource = "none"
ANSWER_SOURCES: tuple[AnswerSource, ...] = cast(
    "tuple[AnswerSource, ...]",
    get_args(AnswerSource),
)

#: Which profile slot an ``identity_question`` asks for (I8). Intent owns the
#: language axis (ADR 0020); the closed label is one ``ProfileSlot`` or ``none``.
#: Compound / unlabeled asks are ``none`` → living writer path (never a canned
#: «имя или место» menu). Legacy wire values ``name``/``location``/``name_and_location``
#: are migrated in ``IdentityAskPolicy.normalize`` for checkpoints/logs.
IdentityAskAxisKind = Literal[
    "none",
    "user.preferred_name",
    "user.locale",
    "user.org",
    "user.location",
]
IDENTITY_ASK_AXIS_DEFAULT: IdentityAskAxisKind = "none"

#: Normalized *output* axis. ``IdentityAskPolicy.normalize`` maps the closed wire
#: label onto one ``ProfileSlot``; the confirm path (``axis_for_slot``) can also
#: carry SED-captured name parts, so the normalized value is wider than the label
#: the classifier prompt declares. Wire stays ``IdentityAskAxisKind``.
IdentityAskAxis = Literal[
    "none",
    "user.preferred_name",
    "user.first_name",
    "user.middle_name",
    "user.last_name",
    "user.locale",
    "user.org",
    "user.location",
]

# Which attachments of the current turn the ask targets (Level 1 priority hierarchy).
#   auto   — no explicit plurality; a general ask covers every eligible file;
#   all    — the ask explicitly covers the whole set ("по всем документам");
#   single — the ask is about one file in the singular; several eligible files
#            then require the file-choice card before any worker runs (020, 055).
# Closed set (010): a new value is a contract change, not a prompt tweak.
AttachmentScope = Literal["auto", "all", "single"]
ATTACHMENT_SCOPE_DEFAULT: AttachmentScope = "auto"
ATTACHMENT_SCOPES: tuple[AttachmentScope, ...] = cast(
    "tuple[AttachmentScope, ...]",
    get_args(AttachmentScope),
)

# Modality filter for the ask ("что на картинке" vs "проанализируй договор").
#   any      — no modality named; every selected scope is eligible;
#   image    — image/* uploads only (WebP/PNG/JPEG scans, OCR path);
#   document — PDF/DOCX/XLSX/text uploads only.
# Closed set (010); the mime → kind mapping lives in ``domain.attachments.context``.
AttachmentModality = Literal["image", "document"]
AttachmentKind = Literal["any", "image", "document"]
ATTACHMENT_KIND_DEFAULT: AttachmentKind = "any"

# Whether the ask targets the files uploaded in *this* turn (the Intent Guard).
#   current_uploads — the uploads are the subject of the ask;
#   none            — the ask is not about them: the fenced text is withheld from
#                     every prompt, so a chitchat or memory turn cannot quote a
#                     document the user set aside.
# P7-A2 (owner 2026-12-06): the *default* is ``none``. A file that is merely sitting
# in the thread is not a request to answer from it; the old default read a missing
# axis as consent and put a whole contract into every later prompt (34.4 % source
# leak in the P7 baseline). A file uploaded in this turn is kept by the upload itself
# (``AttachmentTurnContext``) and an explicit file signal promotes ``current_uploads``,
# so the fail-closed direction loses no evidence the ask actually asked for.
AttachmentFocus = Literal["current_uploads", "none"]
ATTACHMENT_FOCUS_DEFAULT: AttachmentFocus = "none"

# Interactive memory mutation (E2E-01/03). Orthogonal to task_kind: the ask is an
# execution against the memory gate, so a worker must never answer it from prose.
#   save   — «запомни …»: stage platform.save_memory behind a HITL card;
#   forget — «забудь …»: resolve the stored entry, then stage platform.forget_memory.
# Closed set (010): a new mutation is a contract change, not a prompt tweak.
MemoryMutationKind = Literal["none", "save", "forget"]
MEMORY_MUTATION_DEFAULT: MemoryMutationKind = "none"

# Structural length floor: user turn long enough to be a document/payload vs
# phatic ping. Shared by Continuity + Critic (055 — one constant, not copies).
SUBSTANTIVE_USER_PAYLOAD_CHARS = 400

# Intent ``candidate_capabilities`` tags for generation asks. Generation stays a
# ``knowledge_request`` (no new TaskKind): planner sends ``compose`` to reason_only
# (``draft`` keeps retrieval), Formatter keeps the generated text's own shape.
CONTENT_GENERATION_CAPABILITY = "compose"
DOCUMENT_GENERATION_CAPABILITY = "draft"
# Exact body of a file/tool payload (OCR, extract, "дай текст"). No second paraphrase.
VERBATIM_EXTRACTION_CAPABILITY = "verbatim_extraction"

# --- Composer chrome (UI mode pills → routing hints; Track P) ---

# Explicit user mode from the chat composer (Kimi UI Upgrade pills). Closed set (010).
# Orthogonal to task_kind: Continuity/Intent still classify the ask; this axis only
# raises grounding / MCP / researcher-tier floors the user asked for.
ComposerMode = Literal["web_search", "deep_think", "agent"]

# --- Uncertainty disposition (stateless incomplete-input contract, §4) ---

# What the assistant does when the turn is incomplete / uncertain. Closed set (010):
#   clarification      — named gap; default answer would be wrong (HITL/clarify card)
#   default_with_mark  — proceed on a reasonable assumption; mark it (not silent invent)
#   honest_refusal      — out of scope, or required data absent (no-data / refuse)
#   proceed             — evidence sufficient (incl. prior dialog grounds the ask);
#                         no mark / clarify / refuse — not an incomplete-input outcome
#   unknown             — *residual only*: policy could not choose among clarify /
#                         marked-default / refuse. Never user-facing. Downstream MUST
#                         call UncertaintyPolicy.resolve_for_downstream (fallback =
#                         honest_refusal + reason prefix). Do not treat as «не знаю»
#                         prose — that would dump unclassified turns on the user.
# Orthogonal to task_kind: ClarificationGatePolicy / GroundingPolicy feed signals;
# UncertaintyPolicy owns the disposition vocabulary so outcomes are not mixed in prompts.
# Pipeline contract field carries the *resolved* disposition (never raw unknown).
UncertaintyDisposition = Literal[
    "clarification",
    "default_with_mark",
    "honest_refusal",
    "proceed",
    "unknown",
]

#: Dispositions allowed on Formatter/Critic inputs after resolve_for_downstream.
ResolvedUncertaintyDisposition = Literal[
    "clarification",
    "default_with_mark",
    "honest_refusal",
    "proceed",
]

# --- Routing / execution (supervisor, researcher, critic) ---

ExecutionStrategy = Literal[
    "direct_tool_call",
    "retrieve_then_reason",
    "reason_only",
    "code_sandbox",
    "data_analysis",
    "format_only",
    "ack_only",
    "clarify",
    #: Deterministic profile read for ``identity_question`` (SPEC-004 §10 п.2): the tool
    #: is chosen by code, not by a model, so this is not ``direct_tool_call`` — and it
    #: costs no LLM call on a turn whose answer is a stored fact (I8).
    "memory_lookup",
]

type RouteStrategy = ExecutionStrategy

# L1 response-cache allow-list only. Graph Critic skip is decided in
# ``route_after_context`` (social also uses ``format_only`` — must not inherit skip).
# ``ack_only`` is eval/cassette-only; live social is ``format_only`` + Formatter LLM.
LOW_RISK_ROUTE_STRATEGIES: frozenset[RouteStrategy] = frozenset(
    {"format_only"},
)

# --- Response shape (intent → formatter) ---

# Form of the answer *body*, orthogonal to task_kind and routing. ``auto`` means "no
# explicit form requested: the Formatter chooses the block composition". The value set
# is closed (010): a new form is a contract change, not a prompt tweak.
#   comparison_table    — side-by-side comparison of 2+ objects along attributes.
#   document_analysis   — sections/risks/recommendations over one document.
#   plan                — ordered, actionable steps.
#   inventory           — unordered catalogue / bullet list (N items, not a process).
#   prose               — explanation without forced structure.
# ``choice_cards``/``greeting`` are deliberately absent: requires_user_choice and
# task_kind=social_conversation + style_hint already own those outcomes (050).
ResponseShape = Literal[
    "auto",
    "comparison_table",
    "document_analysis",
    "inventory",
    "plan",
    "prose",
]
RESPONSE_SHAPE_DEFAULT: ResponseShape = "auto"

# --- Streaming (SSE) contract per turn ---

# How the user-facing answer is painted during one turn. Closed set (010): a new
# value is a contract change, not an env tweak.
#   structured_incremental — ContentDocument blocks are painted as they close; the
#                            final document is a superset of what was already shown
#                            (no replace, layout_shift_count == 0).
#   buffered               — one final frame, no preview (nothing to replace).
#   legacy_markdown         — GFM token stream + one handover from a worker draft
#                            (deprecated: the notice prose deliberately comes from the same
#                            catalog key as the typed path, and the contract is deleted by
#                            criterion F-01.4 once FORMATTER_ROLLOUT_PCT holds at 100 —
#                            `docs/audit/refactor-playbook-audit-2026-11-23.md`).
StreamingContract = Literal["structured_incremental", "buffered", "legacy_markdown"]
STREAMING_CONTRACT_DEFAULT: StreamingContract = "legacy_markdown"

# --- Per-block display strategy while the document streams (W1) ---

# Which block types may show partial content while their JSON element is still open.
# Closed set (010); owned by ``domain/policies/stream_display.py``.
#   text_delta — the element's prose may be painted as it arrives. Safe only where a
#                prefix is a readable answer in progress (a paragraph).
#   skeleton   — reserved space, no partial content: a half-list or half-table makes
#                the user start reading wrong data.
#   on_close   — nothing at all until the element is complete: partial code or math is
#                misinformation, and a heading is too short to stream usefully.
StreamDisplay = Literal["text_delta", "skeleton", "on_close"]

# --- Generation contract and schema verdict (W0b) ---

# Which contract actually produced the document, after the rollout decision — so a
# metric can compare cohorts without reading agent internals (040). ``legacy_markdown``
# is deprecated: it is deleted by criterion F-01.4 (no extension in the meantime).
FormatterGenerationPath = Literal["schema_first", "legacy_markdown"]

# Verdict of the generation attempt. Closed set (010). Which path emits which value:
#   valid        — the model output validated against ``ContentDocument`` (both paths).
#   invalid      — provider JSON failed the schema (``schema_first``: no repair loop).
#   incomplete   — the provider stopped at the completion ceiling (``finish_reason``
#                  length/max_tokens): the JSON is cut, not malformed. A total, not a
#                  verdict on the model's JSON ability — the schema-validity ratio stays
#                  ``valid / (valid + invalid)`` and must not absorb this bucket (I9/I18,
#                  ADR-0015). The repair for it widens the budget instead of the prompt.
#   empty_blocks — schema-valid document without blocks for a non-empty answer: the
#                  model dropped content the provider does not mark as required.
#   unsupported  — the provider refused ``stream`` + ``json_schema``, so no verdict
#                  exists and this attempt must not enter the validity ratio.
#   refusal      — the provider stopped on a policy refusal (``refusal``,
#                  ``content_filter``, ``SAFETY``…): the model declined, no JSON product
#                  exists, and the attempt must not enter the validity ratio — re-asking
#                  the same prompt is refused again, so no repair is attempted (C25).
#   fallback     — ``legacy_markdown`` could not parse the Markdown after repairs and
#                  the turn is rendered deterministically instead.
# Provider/timeout failures are deliberately absent: ``palatium_agent_errors_total``
# already owns them, and counting a transport failure as a schema failure would put
# a non-schema event in the denominator (050).
FormatterSchemaOutcome = Literal[
    "valid",
    "invalid",
    "incomplete",
    "empty_blocks",
    "unsupported",
    "refusal",
    "fallback",
    # A phatic turn deliberately answered as plain text: no typed contract was
    # requested, so it carries no schema verdict and stays out of the ratio (040).
    "social_plaintext",
]


# Why one streamed ``blocks[]`` element never became a typed ``block_delta``.
#   unparsable — the closed element is not JSON at all (scanner/protocol defect).
#   invalid    — valid JSON that violates the ContentBlock contract (model defect).
# Layout-only violations (an icon outside the UI registry) are normalised before
# validation and never reach this axis: chrome must not cost the block.
PartialBlockOutcome = Literal["unparsable", "invalid"]

# --- Locale repair (F1/F2) ---
#
# ``LocaleRepairOutcome`` is imported at the top from ``domain.types.locale_repair``: the
# F1/F2 commit must not carry this registry, while ``domain.types`` and
# ``domain.policies.types`` keep resolving the axis through here.

# --- Answer writer (single-writer contract, P1a) ---

# Which component owns the user-visible deliverable for one turn. Exactly one writer:
#   worker    — Researcher/worker writes the final GFM; Formatter renders it
#               deterministically (no LLM rewrite, no replacement of the draft).
#   formatter — Formatter is the only writer (restructure, clarify/choice, verbatim,
#               locale mismatch, revision); the worker draft must not reach the client.
# Closed set (010): a new owner is a contract change, not an env tweak.
PresentationOwner = Literal["worker", "formatter"]
PRESENTATION_OWNER_DEFAULT: PresentationOwner = "formatter"

# --- Budget exhaustion (SPEC-004 §10 п.4) ---

# What the turn owes the user when ``max_llm_calls`` runs out. Closed set (010): the two
# outcomes are the only ones the constitution allows — a template answer, or an honest
# exit. "Sorry, the budget ended" is neither, and prose over unread evidence is forbidden
# (I1/I2), so a third value would be a loophole rather than a policy.
#   deterministic — render from what is already known (stored facts, registry card, the
#                   worker's existing draft). A greeting must not break on a counter.
#   honest_exit   — answer only what is proven and name what is not (`missing[]`).
BudgetExhaustedWriter = Literal["deterministic", "honest_exit"]

# --- Untrusted content (attachments, MCP/tool output) ---

# How a payload with detected injection signals may be used. ``allow`` keeps it
# verbatim, ``mask`` redacts the matched spans, ``quarantine``/``reject`` let
# nothing reach the prompt and require human review (020, OWASP LLM01).
UntrustedContentAction = Literal["allow", "mask", "quarantine", "reject"]

# --- Formatter composition style (presentation axis) ---

# Soft composition bias handed to the Formatter as ``style_hint``. Closed set (010):
# a new style is a prompt/contract change. Defined here (not in the agent package) so
# the outbound sanitiser can strip these identifiers without a domain→application
# import; ``application/agents/formatter/config.py`` re-exports them (010).
FormatterStyleHint = Literal[
    "brand_sections_icons",
    "restructure_sections_icons",
    "choice_cards",
    "clarify_open",
    "revise_keep_structure",
    "plain_text",
    "content_generation",
    "document_generation",
    "social_reply",
]
#: Runtime view of the Literal — one source, no hand-maintained copy (010).
FORMATTER_STYLE_HINTS: tuple[FormatterStyleHint, ...] = cast(
    "tuple[FormatterStyleHint, ...]",
    get_args(FormatterStyleHint),
)

# --- Formatter completion budget profile (I9/I18, ADR-0015) ---

# Which completion ceiling one Formatter call may use. The axis is the *shape of the
# output*, not the task kind: grounded JSON repeats every claim inside its citation, so
# the same answer needs roughly twice the tokens of plain prose (ADR-0015). Closed set
# (010): a new profile is a contract change with a written measurement, not an env tweak.
#   prose               — one short utterance / clarification (no document body);
#   extraction          — verbatim quotes and line references, JSON per unit;
#   analysis            — document review: sections, risks, recommendations;
#   comparison          — side-by-side table (attribute column duplicated per row);
#   procedural_drafting — a drafted document (letter, order, project) with clauses;
#   default             — no shape signal: the safe upper bound for the writer.
# The numbers live in ``orchestration/policy.yaml`` (``completion_budget``), never here.
CompletionProfile = Literal[
    "prose",
    "extraction",
    "analysis",
    "comparison",
    "procedural_drafting",
    "default",
]
COMPLETION_PROFILES: tuple[CompletionProfile, ...] = cast(
    "tuple[CompletionProfile, ...]",
    get_args(CompletionProfile),
)
COMPLETION_PROFILE_DEFAULT: CompletionProfile = "default"

__all__ = [
    "ANSWER_SOURCES",
    "ANSWER_SOURCE_DEFAULT",
    "ATTACHMENT_FOCUS_DEFAULT",
    "ATTACHMENT_KIND_DEFAULT",
    "ATTACHMENT_SCOPES",
    "ATTACHMENT_SCOPE_DEFAULT",
    "COMPLETION_PROFILES",
    "COMPLETION_PROFILE_DEFAULT",
    "CONTENT_GENERATION_CAPABILITY",
    "DOCUMENT_GENERATION_CAPABILITY",
    "FILE_REFERENCE_DEFAULT",
    "FORMATTER_STYLE_HINTS",
    "GROUNDING_DEFAULT",
    "IDENTITY_ASK_AXIS_DEFAULT",
    "LOW_RISK_ROUTE_STRATEGIES",
    "MEMORY_MUTATION_DEFAULT",
    "PRESENTATION_OWNER_DEFAULT",
    "RESPONSE_SHAPE_DEFAULT",
    "STREAMING_CONTRACT_DEFAULT",
    "SUBSTANTIVE_USER_PAYLOAD_CHARS",
    "TRANSFORMATION_DEFAULT",
    "VERBATIM_EXTRACTION_CAPABILITY",
    "AgentRole",
    "AnswerSource",
    "AttachmentFocus",
    "AttachmentKind",
    "AttachmentModality",
    "AttachmentScope",
    "BudgetExhaustedWriter",
    "CompletionProfile",
    "ComposerMode",
    "ContinuationKind",
    "ExecutionStrategy",
    "FileReferenceKind",
    "FormatterGenerationPath",
    "FormatterSchemaOutcome",
    "FormatterStyleHint",
    "GroundingMode",
    "IdentityAskAxis",
    "IdentityAskAxisKind",
    "LocaleRepairOutcome",
    "MemoryMutationKind",
    "ModelTier",
    "PartialBlockOutcome",
    "PresentationOwner",
    "ResolvedUncertaintyDisposition",
    "ResponseShape",
    "RouteStrategy",
    "StreamDisplay",
    "StreamingContract",
    "TaskKind",
    "TransformationKind",
    "UncertaintyDisposition",
    "UnderspecificationKind",
    "UntrustedContentAction",
]
