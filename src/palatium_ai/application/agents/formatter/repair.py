# src/palatium_ai/application/agents/formatter/repair.py

"""Formatter schema + locale repair after Markdown stream."""

from __future__ import annotations

import json
import re
import unicodedata

from collections.abc import Iterator
from typing import TYPE_CHECKING, Final, Literal

from pydantic import ValidationError

from palatium_ai.application.agents.formatter.budgets import repair_max_tokens, was_truncated
from palatium_ai.application.agents.formatter.config import (
    FORMATTER_SCHEMA_REPAIR_ATTEMPTS,
    LOCALE_REPAIR_ATTEMPTS,
)
from palatium_ai.application.agents.formatter.document_markdown import document_to_markdown
from palatium_ai.application.agents.formatter.llm_stream import call_formatter_llm, complete
from palatium_ai.application.agents.formatter.markdown_parser import markdown_to_content_document
from palatium_ai.application.agents.formatter.parsing import align_formatter_meta
from palatium_ai.application.agents.formatter.prompts import (
    FORMATTER_LOCALE_REPAIR_PROMPT,
    FORMATTER_REPAIR_PROMPT,
)
from palatium_ai.application.agents.formatter.turn_budget import note_deadline_hit, turn_expired
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.hop_timings import get_hop_collector
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import ContentDocument
from palatium_ai.domain.llm.json_codec import LLMJSONError
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion
from palatium_ai.domain.llm.response_parser import compact_validation_error
from palatium_ai.domain.policies.hop_budget import HopBudgetPolicy
from palatium_ai.domain.policies.locale import ReplyLocalePolicy
from palatium_ai.domain.policies.verbosity import VerbosityPolicy

if TYPE_CHECKING:
    from palatium_ai.domain.agents.agent_config import AgentConfig
    from palatium_ai.domain.ports.harness import HarnessPort

logger = get_logger(__name__)

PARSE_ERRORS = (ValidationError, ValueError, json.JSONDecodeError, TypeError, LLMJSONError)


def hop_skip_repairs() -> bool:
    hop = get_hop_collector()
    return (
        hop is not None
        and HopBudgetPolicy.should_skip_formatter_repairs(
            hop_total_ms=hop.agent_ms(),
            budget_ms=hop.budget_ms,
        ).degrade
    )


def _format_repair_error(exc: Exception) -> str:
    """Compact structured error for the repair prompt — no noisy ``input_value`` dumps."""
    if isinstance(exc, ValidationError):
        return compact_validation_error(exc)
    return str(exc)


async def generate_document(
    *,
    harness: HarnessPort,
    config: AgentConfig,
    messages: list[ChatMessage],
    task_input: FormatterInput,
    max_tokens: int,
    worker_summary: str = "",
    agent_role: str,
    allow_worker_fallback: bool = True,
    mute_stream: bool = False,
) -> tuple[ContentDocument, LLMCompletion]:
    """Parse streamed Markdown into a document; return the completion for W3a citations."""
    verbosity = VerbosityPolicy.to_api_verbosity(VerbosityPolicy.for_transformation(task_input.transformation))
    completion, markdown = await call_formatter_llm(
        harness=harness,
        config=config,
        messages=messages,
        max_tokens=max_tokens,
        verbosity=verbosity,
        worker_summary=worker_summary,
        allow_worker_fallback=allow_worker_fallback,
        mute_stream=mute_stream,
    )
    truncated = was_truncated(completion)
    current_raw = markdown or completion.content
    last_error: Exception | None = None
    # The budget of the attempt that just ran: each repair escalates from *it*, not from
    # the first ceiling, or two length stops buy the same doubled number twice (F7).
    budget = max_tokens

    for attempt in range(FORMATTER_SCHEMA_REPAIR_ATTEMPTS):
        try:
            return markdown_to_content_document(current_raw, task_input), completion
        except PARSE_ERRORS as exc:
            last_error = exc
            if attempt == FORMATTER_SCHEMA_REPAIR_ATTEMPTS - 1:
                break
            if hop_skip_repairs():
                agent_metrics.record_node_execution(agent_role, "hop_budget_skip_schema_repair")
                raise
            if turn_expired():
                # C23: hard ceiling of the whole turn. Same terminal contract as the hop
                # gate — the parse error propagates to the caller's deterministic path.
                note_deadline_hit()
                agent_metrics.record_node_execution(agent_role, "turn_deadline_skip_schema_repair")
                raise
            tokens = repair_max_tokens(budget, truncated=truncated)
            budget = tokens
            logger.warning(
                "formatter markdown invalid, attempting repair",
                attempt=attempt + 1,
                error=str(exc)[:300],
                truncated=truncated,
                repair_max_tokens=tokens,
            )
            repair_messages = [
                *messages,
                ChatMessage(role="assistant", content=current_raw),
                ChatMessage(
                    role="user",
                    content=FORMATTER_REPAIR_PROMPT.format(error=_format_repair_error(exc)),
                ),
            ]
            repair, repair_md = await complete(
                harness=harness,
                config=config,
                messages=repair_messages,
                max_tokens=tokens,
            )
            current_raw = repair_md or repair.content
            truncated = was_truncated(repair)

    if last_error is None:  # pragma: no cover - FORMATTER_SCHEMA_REPAIR_ATTEMPTS >= 1
        raise ValueError("formatter schema repair loop exited without an error")
    raise last_error


#: Blocks whose GFM projection is deliberately lossy: a chart becomes a table and a
#: widget a text line with its href, so a rewrite cannot restore the type. Locale repair
#: is cosmetic and must not cost structure (I1), so such a document is left untouched and
#: counted as ``skipped_unsupported_block`` instead of being silently downgraded.
_UNSUPPORTED_REPAIR_BLOCKS: Final[frozenset[str]] = frozenset({"chart", "widget"})

#: A citation anchor as the client renders it: ASCII brackets, no padding, no leading
#: zero. Anything else (``[ 1 ]``, ``[01]``, ``[1,2]``, full-width brackets) is a citation
#: *shape* the renderer cannot turn into a cite chip, so shipping it leaves the claim
#: looking cited while pointing nowhere (I3).
_CANONICAL_MARKER: Final[re.Pattern[str]] = re.compile(r"\[(0|[1-9]\d*)\]")
#: Bracket groups used only to *find* citation-shaped tokens: one pattern per bracket
#: script, because a full-width pair is a different character, not a formatting variant.
_ASCII_BRACKET_GROUP: Final[re.Pattern[str]] = re.compile(r"\[[^\]\n]{0,24}\]")
_FULLWIDTH_BRACKET_GROUP: Final[re.Pattern[str]] = re.compile("\uff3b[^\uff3d\n]{0,24}\uff3d")
#: A bracket's content that is a *citation attempt*: one number, or several separated by
#: ``,``/``;`` (``[1]``, ``[ 1 ]``, ``[01]``, ``[1,2]``). Prose ranges such as ``[3 - 5]``
#: and references such as ``[см. п. 3]`` are not citation attempts and stay untouched.
_MULTI_DIGITS: Final[re.Pattern[str]] = re.compile(r"^\s*\d+(?:\s*[,;]\s*\d+)*\s*$")
#: Candidate sentence boundaries for the per-sentence anchor check (C): a terminator
#: followed by whitespace, or a newline (the document's own block boundary). Whether a
#: candidate really ends a sentence is decided by :func:`_terminator_is_boundary` — the
#: raw regex cannot tell «т.к.» from a full stop, and an abbreviation cut in half moves
#: the markers between sentences for no reason (a measured false refusal, not a defect
#: in the rewrite).
_SENTENCE_SPLIT: Final[re.Pattern[str]] = re.compile(r"(?<=[.!?…;])\s+|\n+")

#: The letters immediately before a dot: one letter means an initial or an abbreviation
#: letter (``А.``, ``S.``, ``т.``, ``g.``), never a finished word.
_TRAILING_LETTERS: Final[re.Pattern[str]] = re.compile(r"[^\W\d_]+$")

#: Why one repair attempt was refused — a *log* field, never a metric label: the counter
#: stays the closed quadruple (``LocaleRepairOutcome``), because a per-reason series would
#: multiply the label space and make the outcome share incomparable across releases.
#: Every value names the check that actually fired, so the line answers "what exactly did
#: the rewrite break?" without reconstructing it from payloads:
#:   parse_error     — the rewrite was not a document at all.
#: marker_set        — a distinct ``[n]`` was dropped or invented.
#: marker_order      — the set is intact but the sequence is not (a swap, or an anchor
#:                     repeated a different number of times).
#: sentence_group    — the markers moved between sentences (a swap inside one sentence, or
#:                     two anchored sentences merged/split).
#: marker_form       — a citation-shaped token the client cannot render as a chip
#:                     (``[ 1 ]``, ``[01]``, ``[1,2]``, full-width brackets).
type LocaleRepairRejectReason = Literal[
    "parse_error",
    "marker_set",
    "marker_order",
    "sentence_group",
    "marker_form",
]


def _marker_set(text: str) -> tuple[int, ...]:
    """The distinct canonical ``[n]`` anchors of one text, sorted — presence, not order.

    Checked before the order guard so a *dropped or invented* anchor gets its own reason
    (``marker_set``) instead of being reported as a reorder. An anchor repeated twice on
    purpose (="3 дня [1] ... продление [1]") stays legal: the set is unchanged.
    """
    return tuple(sorted({int(match.group(1)) for match in _CANONICAL_MARKER.finditer(text)}))


def _marker_sequence(text: str) -> tuple[int, ...]:
    """A: every canonical ``[n]`` in document order, with repeats (``(1, 2, 1)``).

    Order is the anchor's identity: ``[1]`` on the delivery claim and ``[2]`` on the
    penalty claim is the measurement; the same two numbers swapped cite the wrong quotes.
    """
    return tuple(int(match.group(1)) for match in _CANONICAL_MARKER.finditer(text))


def _terminator_is_boundary(text: str, match: re.Match[str]) -> bool:
    """Whether one candidate boundary (``_SENTENCE_SPLIT`` match) closes a sentence.

    Rules, in order — structural, so Latin and Cyrillic prose are treated the same and no
    abbreviation dictionary is needed:

    * a newline is a block boundary: always a split (blocks are the document's own);
    * ``!``/``?``/``…``/``;`` always end a sentence;
    * a dot is **not** a boundary when the next non-space char is lowercase, a digit or an
      opening bracket («т.к. договор», ``i.e. until``, ``etc. [2]``), or when the dot
      follows a one-letter token (initials and abbreviations: ``А. С.``, ``U.S.``,
      ``e.g.``, ``т.к.``).

    Known deviation: a sentence whose last word is a single letter («План Б. Дальше…»)
    merges with the next one. Both the measured document and the rewrite go through the
    same rule, so a *relative* grouping change is still visible; the deviation is pinned
    in ``tests/unit/test_locale_sentence_splitter.py`` instead of being left implicit.
    """
    whitespace = match.group(0)
    if whitespace.startswith("\n") or "\n" in whitespace:
        return True
    terminator = text[match.start() - 1]
    if terminator != ".":
        return True
    following = text[match.end() : match.end() + 1]
    if following and (following.islower() or following.isdigit() or following in "[("):
        return False
    tail = _TRAILING_LETTERS.search(text[: match.start() - 1].rstrip())
    return tail is None or len(tail.group(0)) > 1


def _sentences(text: str) -> Iterator[str]:
    """Split one text into sentences, keeping abbreviation dots inside their sentence."""
    start = 0
    for match in _SENTENCE_SPLIT.finditer(text):
        if _terminator_is_boundary(text, match):
            yield text[start : match.start()]
            start = match.end()
    yield text[start:]


def _marker_sentences(text: str) -> tuple[tuple[int, ...], ...]:
    """C: the markers of each marker-bearing sentence, as a multiset of sentences.

    Each sentence keeps its own *count and order* of markers, so a swap inside a sentence
    (``[2]`` before ``[1]``) and a merge of two anchored sentences both change the
    multiset. Sentences themselves are not position-bound: order *across* sentences is
    guard A's contract, which keeps the two checks from collapsing into one.
    """
    sentences: list[tuple[int, ...]] = []
    for sentence in _sentences(text):
        numbers = tuple(int(match.group(1)) for match in _CANONICAL_MARKER.finditer(sentence))
        if numbers:
            sentences.append(numbers)
    return tuple(sorted(sentences))


def _is_citation_shaped(token: str) -> bool:
    """True when a bracket group is a citation attempt rather than ordinary prose."""
    normalized = unicodedata.normalize("NFKC", token)
    inner = normalized[1:-1]
    return bool(_MULTI_DIGITS.match(inner))


def _non_canonical_markers(text: str) -> tuple[str, ...]:
    """Citation-shaped bracket groups that are *not* the canonical ``[n]`` (deduplicated).

    Checked on the raw text on purpose: NFKC would turn a full-width pair into ``[1]`` and
    hide the defect, while the renderer's own ASCII pattern still would not match it.
    """
    found: list[str] = []
    for pattern in (_ASCII_BRACKET_GROUP, _FULLWIDTH_BRACKET_GROUP):
        for match in pattern.finditer(text):
            token = match.group(0)
            if not _is_citation_shaped(token):
                continue
            if _CANONICAL_MARKER.fullmatch(token):
                continue
            if token not in found:
                found.append(token)
    return tuple(found)


def _refused_rewrite(
    *,
    projected: str,
    rewritten: str,
) -> tuple[LocaleRepairRejectReason, dict[str, object]] | None:
    """The first anchor check the rewrite fails, and the payload explaining it.

    A single choke point for the diagnostics: the loop has one refusal branch, so adding a
    guard cannot quietly raise the method's complexity and a forgotten ``return current``
    is impossible. Order matters — the *narrowest* diagnosis wins:

    * ``marker_form`` — a citation-shaped token the client cannot render (``[ 1 ]``,
      ``[01]``, ``[1,2]``, full-width brackets). Checked first: such a token is invisible
      to the canonical pattern, so every later comparison would pass by ignoring it.
    * ``marker_set`` — a distinct ``[n]`` disappeared or appeared: a measured claim lost
      its source (I3). Checked before order so a drop is not reported as a reorder.
    * ``marker_order`` — the same anchors in another arrangement (a swap between claims,
      or one anchor repeated a different number of times).
    * ``sentence_group`` — the markers moved *between* sentences (a swap inside one
      sentence, or two anchored sentences merged/split).
    """
    non_canonical = _non_canonical_markers(rewritten)
    if non_canonical:
        return "marker_form", {"rejected_markers": non_canonical}
    if _marker_set(projected) != _marker_set(rewritten):
        return "marker_set", {
            "sent_markers": _marker_set(projected),
            "received_markers": _marker_set(rewritten),
        }
    if _marker_sequence(projected) != _marker_sequence(rewritten):
        return "marker_order", {
            "sent_markers": _marker_sequence(projected),
            "received_markers": _marker_sequence(rewritten),
        }
    if _marker_sentences(projected) != _marker_sentences(rewritten):
        return "sentence_group", {
            "sent_markers": _marker_sentences(projected),
            "received_markers": _marker_sentences(rewritten),
        }
    return None


def _reject_repair(
    *,
    locale: str,
    reason: LocaleRepairRejectReason,
    **fields: object,
) -> None:
    """Count one refused rewrite and log *why* — the only place that counts a rejection.

    The metric stays the closed ``failed_kept_document`` series (one label, no reason):
    the reason is diagnostic, and putting it on the counter would let a new check mint a
    series. The event name is constant and ``reason`` is the discriminator, so a log
    filter that names one check keeps working when the others are extended.
    """
    agent_metrics.record_locale_repair(outcome="failed_kept_document")
    logger.warning(
        "formatter.locale_repair_rejected",
        response_locale=locale,
        reason=reason,
        **fields,
    )


def _has_unsupported_block(document: ContentDocument) -> bool:
    return any(block.type in _UNSUPPORTED_REPAIR_BLOCKS for block in document.blocks)


def _with_preserved_meta(candidate: ContentDocument, current: ContentDocument) -> ContentDocument:
    """Carry the answer's measurements across a rewrite (F2).

    The rewrite is a *new* document, so ``align_formatter_meta`` recomputes confidence from
    the parser's default (it lands on the pipeline floor), sanitizes an empty
    ``source_refs`` and leaves ``citations`` empty. Those five fields describe *this
    answer*, not the model's wording: confidence was measured, a citation's quote is the
    source verbatim (I3 — never translated), ``requires_review`` is the turn's trust state,
    and ``interaction`` decides whether the client mints HITL cards. ``provenance`` and
    ``assumption`` are deliberately not carried: ``TrustNotices.apply`` has just re-derived
    them from the turn, and copying the old values would freeze one axis.
    """
    meta = candidate.meta.model_copy(
        update={
            "confidence": current.meta.confidence,
            "requires_review": current.meta.requires_review,
            "citations": current.meta.citations,
            "source_refs": current.meta.source_refs,
            "interaction": current.meta.interaction,
        }
    )
    return candidate.model_copy(update={"meta": meta})


def _prose_language(prose: str) -> str:
    """The language tag the answer's own prose resolves to (``ru``/``en``/``zh``/…).

    ``ReplyLocalePolicy.resolve`` answers the region too (``ru-RU``); the log asks which
    *language* the model wrote, so the subtag is dropped here instead of downstream.
    """
    return (ReplyLocalePolicy.resolve(user_text=prose) or "und").split("-", 1)[0]


async def maybe_repair_locale_gated(
    *,
    harness: HarnessPort,
    config: AgentConfig,
    messages: list[ChatMessage],
    document: ContentDocument,
    task_input: FormatterInput,
    max_tokens: int,
    agent_role: str,
) -> ContentDocument:
    if hop_skip_repairs():
        agent_metrics.record_node_execution(agent_role, "hop_budget_skip_locale_repair")
        agent_metrics.record_locale_repair(outcome="skipped_budget")
        return document
    if turn_expired():
        note_deadline_hit()
        agent_metrics.record_node_execution(agent_role, "turn_deadline_skip_locale_repair")
        return document
    return await maybe_repair_locale(
        harness=harness,
        config=config,
        messages=messages,
        document=document,
        task_input=task_input,
        max_tokens=max_tokens,
        agent_role=agent_role,
    )


async def maybe_repair_locale(
    *,
    harness: HarnessPort,
    config: AgentConfig,
    messages: list[ChatMessage],
    document: ContentDocument,
    task_input: FormatterInput,
    max_tokens: int,
    agent_role: str = "formatter",
) -> ContentDocument:
    locale = ReplyLocalePolicy.normalize(task_input.response_locale) or "und"
    if locale == "und":
        return document
    prose = ReplyLocalePolicy.document_prose(document)
    if ReplyLocalePolicy.prose_matches_locale(prose, locale):
        return document
    if _has_unsupported_block(document):
        # A chart/widget would come back as a table/text line: the language is cosmetic,
        # the block is the answer. Leave the document exactly as it is and make the skip
        # visible, so "repair never happens for documents with a chart" is a measured fact
        # rather than a silent hole. Restoring the types through the prompt is a separate
        # change (MASTER_PLAN §3.2), driven by this counter.
        agent_metrics.record_locale_repair(outcome="skipped_unsupported_block")
        logger.info(
            "formatter.locale_repair_skipped",
            response_locale=locale,
            reason="unsupported_block",
        )
        return document
    logger.warning(
        "formatter locale mismatch, attempting repair",
        response_locale=locale,
        # The language the answer is actually *written* in, read from its prose. The
        # document's ``locale`` field is not evidence: the boundary already pinned it to
        # this turn, so logging it printed ``document_locale=en-US`` over a Russian body
        # and the line could not answer "which language did the model write?".
        document_lang=_prose_language(prose),
    )
    current = document
    for _ in range(LOCALE_REPAIR_ATTEMPTS):
        if turn_expired():
            # C23: the rewrite is cosmetic — never start one past the turn ceiling; keep
            # the valid document the turn already has (same contract as the hop gate).
            note_deadline_hit()
            agent_metrics.record_node_execution(agent_role, "turn_deadline_skip_locale_repair")
            return current
        projected = document_to_markdown(current)
        repair_messages = [
            *messages,
            # The repair asks for a Markdown rewrite, so it must receive Markdown: the
            # document's GFM projection keeps tables, kv panels and steps, while
            # ``plain_text()`` flattened them into prose the reparsed answer could not
            # carry (F2).
            ChatMessage(role="assistant", content=projected),
            ChatMessage(
                role="user",
                content=FORMATTER_LOCALE_REPAIR_PROMPT.format(locale=locale),
            ),
        ]
        repair, repair_md = await complete(
            harness=harness,
            config=config,
            messages=repair_messages,
            max_tokens=max_tokens,
        )
        rewritten = repair_md or repair.content
        try:
            parsed = markdown_to_content_document(rewritten, task_input)
        except PARSE_ERRORS as exc:
            # Locale repair is cosmetic (070): a broken rewrites must not discard the
            # valid document the turn already has. Returning ``current`` keeps the
            # answer; the counter makes the lost repair visible (F1).
            _reject_repair(locale=locale, reason="parse_error", error=str(exc)[:300])
            return current
        refused = _refused_rewrite(projected=projected, rewritten=rewritten)
        if refused is not None:
            reason, fields = refused
            _reject_repair(locale=locale, reason=reason, **fields)
            return current
        candidate = _with_preserved_meta(align_formatter_meta(parsed, task_input), current)
        current = candidate
        if ReplyLocalePolicy.prose_matches_locale(
            ReplyLocalePolicy.document_prose(current),
            locale,
        ):
            agent_metrics.record_locale_repair(outcome="repaired")
            return current
    logger.warning("formatter locale repair exhausted", response_locale=locale)
    # Ran the whole attempt budget and never reached the requested locale: kept the
    # last valid document, so it is a failed repair — not ``repaired`` just because a
    # document came back. Counting it is what makes "repair never works for locale X"
    # visible instead of looking like a locale that simply matched.
    agent_metrics.record_locale_repair(outcome="failed_kept_document")
    return current
