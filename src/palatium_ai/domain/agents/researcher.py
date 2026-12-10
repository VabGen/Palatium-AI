# src/palatium_ai/domain/agents/researcher.py

"""Контракты агента Researcher."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from palatium_ai.domain.agents.evidence import QUOTE_MAX_CHARS, FindingKind, WorkerResult
from palatium_ai.domain.memory import DialogTurnWindow
from palatium_ai.domain.types.axes import TASK_CLASS_DEFAULT, TaskClass

from .context_packet import ContextPacket
from .contracts import TaskResult

WorkerKind = Literal["researcher", "coder", "analyst"]

# Stable failure when planned MCP args cannot be built/validated.
RESEARCHER_TOOL_ARGS_INVALID = "researcher_tool_args_invalid"
# Upper bound for the evidence excerpt handed to Critic as an allowed PII source.
# It mirrors the file-body ceiling, so a full contract still fits (020).
EVIDENCE_EXCERPT_MAX_CHARS = 24_000
# Thread file re-read: the reference could not be resolved to exactly one owner file.
# Retrying cannot change the thread's contents — the graph must not revise on this.
ATTACHMENT_REFERENCE_UNRESOLVED = "attachment_reference_unresolved"
# Machine codes. Formatter maps them; they are not user-facing prose.
MCP_EMPTY_RESULT = "mcp_empty_result"
#: The search scope holds no documents at all (EXISTS probe on a zero-hit search). A
#: different sentence from a plain miss: the user can act on "nothing is loaded here",
#: while "rephrase" would be a lie about a corpus that does not exist yet.
MCP_EMPTY_CORPUS_RESULT = "mcp_empty_corpus"
MCP_TOOL_ERROR = "mcp_tool_error"
# The MCP server could not be reached at all (transport down / circuit open). The
# answer is a degradation notice, never a tool-error line (Level 5, 035).
MCP_SERVER_UNAVAILABLE = "mcp_server_unavailable"
# Adaptive grounding: required retrieval returned empty — ask user for source.
GROUNDING_REQUIRED_EMPTY = "grounding_required_empty"
# Adaptive grounding: retrieval was empty because the scope holds no documents at all.
# Same clarify gate as above, different sentence — "load a document" is actionable, while
# "rephrase your question" would misdescribe an empty corpus.
GROUNDING_REQUIRED_EMPTY_CORPUS = "grounding_required_empty_corpus"
# Required grounding, measured evidence empty: the worker wrote prose nothing in the source
# supports. A distinct code from the one above — "we found no source" and "we read the source
# and cannot point at the sentence" need different user-facing answers (I2, I7).
GROUNDING_REQUIRED_NO_EVIDENCE = "grounding_required_no_evidence"
# The worker named the gap («a source is needed») and wrote no question of its own. The turn
# still owes the user a question, but the sentence is *copy for this machine reason* — it lives
# in the formatter's locale map next to ``mcp_tool_error``, resolved like ``refusal_reason``,
# never authored at the node (owner S1).
CLARIFICATION_SOURCE_REQUIRED = "clarification_source_required"
# The ask operates on the conversation itself, and no transcript reached the worker: the
# turn owes the requisite, never a retelling of a dialog nobody read (I7, live 2026-11-30).
CLARIFICATION_DIALOG_WITHHELD = "clarification_dialog_withheld"


class ResearcherInput(BaseModel):
    """Вход Researcher агента."""

    model_config = {"frozen": True}

    task_id: str
    context_packet: ContextPacket
    prior_context: str | None = Field(default=None, max_length=8_000)
    mcp_tool_output_max_chars: int = Field(default=3000, ge=500, le=16_000)
    revision_feedback: str | None = Field(default=None, max_length=4_000)
    dialog_window: DialogTurnWindow | None = None
    #: The ask operates on the conversation, but no transcript reached this worker. Set by
    #: the builder from policy state, never by the model: with the window withheld the only
    #: honest answer is a request for the requisite, and prose about the dialog would be a
    #: claim nobody read (I7 — "empty" is a measurement, not an absence of input).
    dialog_withheld: bool = False
    memory_hints: tuple[str, ...] = ()
    #: Continuity transformation axis (expand/shorten/rewrite) — drives expand repair.
    transformation: str = "none"
    #: Continuity prior-bound flag — Continuity expand of a prior answer (not first-pass).
    refers_to_prior: bool = False
    #: Verbatim user ask before Contextualizer enrichment. Expand fragment ranking and
    #: the ExpandAnswerPolicy gate prefer this over ``context_packet.user_text`` so a
    #: ballooned rewrite cannot drop the topic token («неустойку») — I23 / ADR 0028.
    raw_user_text: str = Field(default="", max_length=8_000)
    #: Dialog locale (sticky thread locale), never the prose of the previous assistant
    #: answer: expand copy follows the person's language, not the language of the answer
    #: it is expanding (P7-D). Empty means "not supplied" and resolves from the ask alone.
    response_locale: str = Field(default="", max_length=35)
    #: The turn's resolved source decision (P7-A4), supplied by orchestration from the
    #: routing intent — the same value the writer and the refusal gate read. Empty means
    #: "not supplied" (a replay or a unit fixture): the fast path then trusts the fence it
    #: was handed, because a source decision invented here would be a second axis.
    answer_source: str = Field(default="", max_length=32)
    #: P9 C2/C3 (SPEC-009): what the person asked for, from the classifier. Carried raw
    #: with its own confidence — the worker does not decide the class, it asks
    #: ``TaskClassPolicy`` whether the label is trusted (below the threshold the class is
    #: ignored and the turn takes the safe source-verified path, never a refusal).
    task_class: TaskClass = TASK_CLASS_DEFAULT
    task_class_confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class ResearcherFinding(BaseModel):
    """A claim the model makes plus the sentence it says it copied (SPEC-001 §4, I1/I3).

    ``claim`` and ``quote`` are checkable: the claim is the worker's own sentence, the quote
    must be a verbatim substring of the body the model was given. ``kind`` is the closed
    analysis taxonomy shared with ``Finding`` — without it every claim collapses to
    ``fact`` and ``document_analysis`` paints a single «Факты» list. ``page`` is deliberately
    absent — the model does not know the page, it guesses, and a wrong page is a false
    anchor. The page is derived from our own ``[[page N]]`` markers where the quote was found.
    """

    model_config = {"frozen": True}

    claim: str = Field(min_length=1, max_length=500)
    #: Copied text, not a paraphrase. ``min_length=8`` matches ``Evidence.quote``: short norms
    #: are legitimate, and uniqueness in the source (not length) is the real defence.
    quote: str = Field(min_length=8, max_length=QUOTE_MAX_CHARS)
    #: Closed set; salvage parsers default unknown/absent labels to ``fact``.
    kind: FindingKind = "fact"


class ResearcherOutput(BaseModel):
    """Результат аналитического/поискового ответа."""

    model_config = {"frozen": True}

    summary: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    sources_used: tuple[str, ...] = Field(default_factory=tuple)
    #: What the answer claims, with the quote that backs each claim. An empty tuple is honest:
    #: an answer that cites nothing is not a failure, it is an answer with no evidence — and
    #: the graph says so instead of guessing (I1).
    findings: tuple[ResearcherFinding, ...] = ()
    grounding_satisfied: bool = False
    grounding_degraded: bool = False
    cannot_answer_without_source: bool = False
    #: Bounded excerpt of the evidence this answer was written over (MCP body / fence).
    #: It is a *turn input* for the constitution (020): a contract number or phone the
    #: user asked us to summarize is a legitimate quote, not an invented PII leak.
    #: Never streamed to the client — only Critic consumes it as an allowed source.
    evidence_excerpt: str = Field(default="", max_length=EVIDENCE_EXCERPT_MAX_CHARS)
    #: Reader metadata, never parsed from the LLM payload: which attachment ``evidence_excerpt``
    #: came from. It is what lets the I1 producer cite a real ``attachment_id`` instead of a
    #: guess (SPEC-001 §5). ``None`` when the body came from several files or from no file.
    evidence_attachment_id: UUID | None = None
    #: The measured record, produced by the path that held the **whole** attachment text. It is
    #: absent for unmeasured turns (no attachment body in hand), and that is different from
    #: "measured empty" — an I7 distinction the graph must not blur (SPEC-001 §5).
    measured: WorkerResult | None = None
    #: MCP tools that executed successfully and returned a non-empty payload this turn.
    #: Produced by the tool path itself (``mcp_outcome_to_output``), never parsed from the
    #: model: it is the measured proof ``ProvenancePolicy`` needs when a structured stub
    #: yields no quote-backed finding (G12) without inventing one (I3).
    tool_evidence: tuple[str, ...] = ()


class ResearcherTaskResult(TaskResult):
    """TaskResult с типизированным output для Researcher.

    Shared graph ``execution`` slot also holds coder/analyst drafts; ``worker_kind``
    preserves the origin so Critic/Formatter can gate without inventing a second state field.
    """

    output: ResearcherOutput | None = None
    grounding_satisfied: bool = False
    grounding_degraded: bool = False
    cannot_answer_without_source: bool = False
    #: The clarify question is "nothing is loaded in this scope", not "nothing matched".
    #: Travels beside ``cannot_answer_without_source`` so the parallel merge can keep the
    #: distinction (a lost flag would re-word an empty corpus as a plain miss).
    empty_corpus: bool = False
    worker_kind: WorkerKind = "researcher"
    worker_language: str = ""
    worker_findings: tuple[str, ...] = ()
    #: Successful read-tool executions that back this turn (see ``ResearcherOutput``).
    tool_evidence: tuple[str, ...] = ()
    #: Measured evidence record for an answer written over one attachment (SPEC-001 §5).
    #: ``None`` means "not measured" — no attachment body was in hand — and the log says so
    #: instead of reporting a zero that looks like a violation (I7: no verdict without data).
    worker_result: WorkerResult | None = None
