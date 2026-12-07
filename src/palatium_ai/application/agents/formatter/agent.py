# src/palatium_ai/application/agents/formatter/agent.py

"""Formatter — BaseAgent implementation (030).

Two generation contracts, selected by ``FormatterConfig.formatter_mode``:
- ``legacy`` (default): stream GFM Markdown → parse to ContentDocument → align meta
  → optional locale repair. On hard failure: deterministic fallback.
- ``schema_first`` (canary): provider-enforced ``json_schema`` ContentDocument → align
  meta. A schema refusal or an unparseable answer gets exactly one repair on the *same*
  schema and then a deterministic answer (``_schema_failure_output``); it never downgrades
  to ``legacy``/free text (I9, I18).
"""

from __future__ import annotations

from time import perf_counter
from typing import TYPE_CHECKING, Literal

from pydantic import ValidationError

from palatium_ai.application.agents.formatter.answer_delta import (
    emit_content_document,
    emit_document_block,
    emit_document_title,
    emit_notice_prose,
    emit_structured_answer_delta,
)
from palatium_ai.application.agents.formatter.budgets import formatter_max_tokens, repair_max_tokens
from palatium_ai.application.agents.formatter.fallback import failure_or_fallback, fallback_document, invalid_output
from palatium_ai.application.agents.formatter.llm_stream import (
    FIRST_TOKEN_FALLBACK_SECONDS,
    first_token_fallback_watch,
)
from palatium_ai.application.agents.formatter.parsing import (
    align_formatter_meta,
    build_formatter_prompt_parts,
    build_formatter_user_message,
    build_formatter_user_payload,
    decode_formatter_input,
    formatter_attachment_stats,
    parse_formatter_document,
    resolve_style_hint,
)
from palatium_ai.application.agents.formatter.partial_document import PartialDocumentScanner
from palatium_ai.application.agents.formatter.prompts import (
    formatter_schema_prompt,
    formatter_system_prompt,
)
from palatium_ai.application.agents.formatter.repair import (
    PARSE_ERRORS,
    generate_document,
    maybe_repair_locale_gated,
)
from palatium_ai.application.agents.formatter.turn_budget import (
    FormatterTurnBudget,
    begin_turn,
    count_llm_call,
    end_turn,
    note_deadline_hit,
    turn_expired,
)
from palatium_ai.core.config.formatter import FormatterMode
from palatium_ai.core.logging import get_logger
from palatium_ai.core.logging.context import user_id_var
from palatium_ai.core.observability.formatter_rollout import resolve_formatter_mode
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.observability.tracing import traceable
from palatium_ai.domain.agents.base import BaseAgent
from palatium_ai.domain.agents.messages import AgentInput, AgentOutput
from palatium_ai.domain.attachments.citations import attachment_ids_by_label
from palatium_ai.domain.content import ContentDocument
from palatium_ai.domain.content.citations import CitationRef, normalize_citations
from palatium_ai.domain.content.lint import ContentLint
from palatium_ai.domain.llm.errors import LLMRefusalError, StructuredOutputUnsupportedError
from palatium_ai.domain.llm.json_codec import LLMJSONError
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion, completion_outcome
from palatium_ai.domain.llm.response_parser import compact_validation_error
from palatium_ai.domain.policies.completion_budget import resolve_completion_profile
from palatium_ai.domain.policies.grounded_answer import GroundedAnswerPolicy
from palatium_ai.domain.policies.locale import ReplyLocalePolicy
from palatium_ai.domain.policies.prompt_assembly import PromptAssemblyPolicy
from palatium_ai.domain.policies.shape import ShapeRecipe, ShapeRecipePolicy
from palatium_ai.domain.policies.turn_budget import BudgetExhaustedError
from palatium_ai.domain.policies.types import CompletionProfile
from palatium_ai.domain.policies.verbosity import VerbosityPolicy

if TYPE_CHECKING:
    from uuid import UUID

    from palatium_ai.application.agents.formatter.partial_document import PartialFrame
    from palatium_ai.domain.agents.agent_config import AgentConfig
    from palatium_ai.domain.agents.formatter import FormatterInput
    from palatium_ai.domain.ports.harness import HarnessPort

logger = get_logger(__name__)

# Re-exports for unit tests that import / monkeypatch helpers via this module.
_first_token_fallback_watch = first_token_fallback_watch
_repair_max_tokens = repair_max_tokens
_FIRST_TOKEN_FALLBACK_SECONDS = FIRST_TOKEN_FALLBACK_SECONDS


def _elapsed_ms(started: float) -> float:
    """Wall time since ``started`` (a ``perf_counter`` mark), in milliseconds."""
    return (perf_counter() - started) * 1000.0


def _log_formatter_completion(
    *,
    task_id: UUID,
    profile: CompletionProfile,
    max_tokens: int,
    completion: LLMCompletion | None,
    outcome: str,
    duration_ms: float | None = None,
    refusal_reason: str | None = None,
) -> None:
    """One line per Formatter generation attempt: why it stopped, not just that it failed.

    ADR-0015: the incident looked like ``invalid_json`` because ``finish_reason`` was
    never logged. A length stop and a malformed answer are different defects — the first
    widens the budget, the second repairs the prompt — so the measurement must see them
    apart. Only counts and reasons here; never prose (020).

    ``refusal_reason`` exists because a refusal never returns a completion: the harness
    raises on the typed ``finish_reason`` before any parse (C25), so the attempt's reason
    would otherwise be reported as ``unknown`` and a policy decline would read as a
    provider gap.

    ``duration_ms`` is measured at the call site: ``policy.yaml`` carries a latency
    reference per profile, and a threshold whose input is never emitted is a gate that
    cannot fire (``scripts/measure_completion_budget.py --check`` reads this field).
    """
    kind = completion_outcome(completion.finish_reason) if completion is not None else "complete"
    truncated = kind == "incomplete"
    payload = {
        "task_id": str(task_id),
        "completion_profile": profile,
        "max_tokens": max_tokens,
        "finish_reason": refusal_reason or (completion.finish_reason if completion is not None else None) or "unknown",
        "completion_tokens": completion.usage.completion_tokens if completion is not None else 0,
        "content_chars": len(completion.content) if completion is not None else 0,
        "duration_ms": round(duration_ms, 1) if duration_ms is not None else None,
        "outcome": outcome,
        "truncated": truncated,
        "refused": kind == "refusal" or refusal_reason is not None,
    }
    if truncated or payload["refused"]:
        logger.warning("formatter.completion", **payload)
    else:
        logger.info("formatter.completion", **payload)


def _with_measured_gaps(document: ContentDocument, *, task_input: FormatterInput) -> ContentDocument:
    """Attach the worker's measured gaps to a deterministic draft (honest exit, I7).

    A schema failure ends in a *deterministic* answer, never in free prose. ``partial`` is
    not enough on its own: the user must see what the worker could not verify, and the
    only lawful source for that line is ``worker_missing`` — the worker's own
    measurement. With no measured gaps the callout is omitted (inventing "missing" would
    be a false blame, I7) and only ``requires_review`` marks the turn as unverified.
    """
    from palatium_ai.application.agents.formatter.messages import localized_message, missing_copy_keys
    from palatium_ai.domain.content.content_document import CalloutBlock

    user_text = task_input.context_packet.user_text or ""
    missing = tuple(item.strip() for item in task_input.worker_missing if item.strip())
    blocks = list(document.blocks)
    title_key, line_key = missing_copy_keys(task_input.worker_missing_scope)
    line = localized_message(task_input.response_locale, line_key, user_text=user_text) if missing else ""
    title = localized_message(task_input.response_locale, title_key, user_text=user_text) if missing else ""
    if missing and line and title:
        blocks.append(
            CalloutBlock(
                tone="warning",
                title=title or None,
                body=line.format(items="; ".join(missing[:5])),
            )
        )
    elif missing:
        # The locale has no reviewed ``grounded_missing_line`` (F4: no English fallback).
        # The gap codes themselves are measured data, not catalog copy, so they still go
        # out in a warning callout: a partial answer must never look complete (I7). The
        # counter is the seam — the catalog PR fills this key first, and until then the
        # missing explanation is visible per locale instead of being silently dropped.
        agent_metrics.record_gap_line_missing(locale=task_input.response_locale)
        blocks.append(
            CalloutBlock(
                tone="warning",
                icon="warning",
                body="; ".join(missing[:5]),
            )
        )
    meta = document.meta.model_copy(update={"requires_review": True})
    return document.model_copy(update={"blocks": tuple(blocks), "meta": meta})


def _structured_blocks_painted() -> bool:
    """True when at least one typed ``block_delta`` already reached the client."""
    from palatium_ai.application.services.turn_sse_bridge import get_turn_sse_bridge

    bridge = get_turn_sse_bridge()
    return bridge is not None and bridge.sse_first_block_recorded


def _paint_turn_notices_before_stream(task_input: FormatterInput) -> int:
    """Paint the turn's server-assigned notices as the first frames (ADR 0022/0023, I21).

    The provenance and assumption verdicts are known before the Formatter starts, so the
    guarantees must not wait for ``result``: they are painted here, from the typed turn
    state, with no model call and no model text.

    Returns the number of typed notice blocks painted. Callers offset the scanner's block
    indexes by it, because ``align_formatter_meta`` prepends exactly this tuple to the
    final document — the client then upserts the same positions (040).

    Carrier is contract-bound, not cosmetic:

    * ``structured_incremental`` — a ``block_delta`` (the client renders it through the
      final ``BlockRenderer``);
    * ``legacy_markdown`` — prose. ``ChatShell.onBlockDelta`` clears the markdown preview
      on the first typed frame and ignores later prose deltas, so one lone notice block
      would blank the streamed answer until ``result``.

    Both carriers use the same catalog lines from the same renderer: no second mechanism.

    Stream rollback is impossible: if the LLM errors after this emit, the user already saw
    the notice. Failure paths append an error frame after it (not erase it) — the notice is
    about the turn's state, not about the luck of generation.
    """
    from palatium_ai.application.agents.formatter.notices import TrustNotices
    from palatium_ai.application.services.turn_sse_bridge import get_turn_sse_bridge

    blocks = TrustNotices.for_turn(task_input)
    if not blocks:
        return 0
    bridge = get_turn_sse_bridge()
    # No bridge: nothing can be painted, but tests and non-SSE callers still see the typed
    # path (and the index offset) they would get on the structured contract.
    structured = bridge is None or bridge.structured_preview_active()
    if structured:
        for index, block in enumerate(blocks):
            emit_document_block(index=index, block=block, notice=True)
        return len(blocks)
    for line in TrustNotices.lines_for_turn(task_input):
        emit_notice_prose(line)
    return 0


def _paint_partial_frames(frames: list[PartialFrame], *, painted_prose: bool, index_offset: int = 0) -> bool:
    """Paint one batch of closed document frames; return the prose-painted flag.

    Typed frame first: the client prefers it and renders the same ``BlockRenderer``
    as the final document. Under ``structured_incremental`` the typed surface is the
    only preview — never dual-emit ``answer_delta`` (even for an untyped / coerced-
    away element). Markdown then BlockRenderer is a layout shift (040). Prose
    dual-emit remains for legacy clients only.
    The document title is not a block, so it gets its own typed frame before the
    blocks: painting it as prose first would move the text when blocks take over.

    ``index_offset`` is the number of server-assigned notice blocks prepended at the
    boundary: the model's ``blocks[0]`` is the document's ``blocks[offset]``.
    """
    from palatium_ai.application.services.turn_sse_bridge import get_turn_sse_bridge

    structured = (bridge := get_turn_sse_bridge()) is not None and bridge.structured_preview_active()
    for frame in frames:
        if frame.index < 0:
            emit_document_title(frame.text)
            continue
        if frame.block is not None:
            emit_document_block(index=frame.index + index_offset, block=frame.block)
            if structured:
                continue
        elif structured:
            # No typed block → wait for the next valid element / final document.
            continue
        if not frame.text:
            continue
        if frame.continues_prose:
            # Same paragraph, next delta: no break, no whitespace trimming —
            # a stripped boundary would glue words together on screen.
            emit_structured_answer_delta(frame.text, separator="", keep_whitespace=True)
        else:
            emit_structured_answer_delta(frame.text, separator="\n\n" if painted_prose else "")
        painted_prose = True
    return painted_prose


class FormatterAgent(BaseAgent):
    """Compiles ContentDocument for UI render (Markdown or schema-first)."""

    def __init__(
        self,
        harness: HarnessPort,
        config: AgentConfig,
        *,
        mode: FormatterMode = "legacy",
        rollout_pct: int = 100,
        shape_precheck: bool = False,
    ) -> None:
        super().__init__(harness, config)
        self._mode: FormatterMode = mode
        self._rollout_pct: int = rollout_pct
        self._shape_precheck: bool = shape_precheck

    @property
    def config(self) -> AgentConfig:
        return self._config

    @property
    def mode(self) -> FormatterMode:
        return self._mode

    @property
    def rollout_pct(self) -> int:
        return self._rollout_pct

    def get_required_context_keys(self) -> list[str]:
        return [
            "context_packet_json",
            "worker_summary",
            "critic_summary",
            "requires_review",
            "requires_user_choice",
            "underspecification_kind",
            "revision_feedback",
            "response_locale",
            "project_agents_md",
        ]

    def get_available_tools(self) -> list[str]:
        return []

    @traceable(name="formatter.run")
    async def run(self, input: AgentInput) -> AgentOutput:
        agent_metrics.record_node_execution(self._config.role, "run")
        task_input = decode_formatter_input({**input.context, "_task_id": str(input.task_id)})
        effective_mode = resolve_formatter_mode(self._mode, self._rollout_pct, user_id_var.get())
        started = perf_counter()
        # One absolute deadline for the whole turn (C23): the nested retry budgets below
        # see it through a contextvar, so no signature has to carry it.
        turn, turn_token = begin_turn()
        try:
            output = (
                await self._run_schema_first(input, task_input)
                if effective_mode == "schema_first"
                else await self._run_legacy(input, task_input)
            )
        finally:
            end_turn(turn_token)
            # Mode-split latency for the canary A/B: both cohorts share one process, so
            # comparing schema_first against the legacy baseline needs this label.
            agent_metrics.record_node_execution(
                self._config.role,
                f"formatter:{effective_mode}",
                duration_seconds=perf_counter() - started,
            )
            self._record_turn_budget(task_input, turn=turn, elapsed_seconds=perf_counter() - started)
        self._record_shape_verdict(task_input, output)
        self._record_content_lint(task_input, output)
        self._record_icon_coverage(output)
        return output

    def _record_turn_budget(
        self,
        task_input: FormatterInput,
        *,
        turn: FormatterTurnBudget,
        elapsed_seconds: float,
    ) -> None:
        """Close the turn ledger: LLM-call histogram, deadline counter, one log line (C23).

        The log carries counts and timings only — never document text (I2/I4).
        """
        agent_metrics.record_formatter_turn(llm_calls=turn.llm_calls, deadline_hit=turn.deadline_hit)
        logger.info(
            "formatter.turn_budget",
            task_id=str(task_input.task_id),
            llm_calls=turn.llm_calls,
            deadline_seconds=turn.deadline_seconds,
            elapsed_ms=_elapsed_ms(turn.started_at),
            deadline_hit=turn.deadline_hit,
            total_ms=round(elapsed_seconds * 1_000, 1),
        )

    def _record_icon_coverage(self, output: AgentOutput) -> None:
        """Observe heading-icon density after PresentationIconPolicy enrich (F5)."""
        document = output.output
        if not isinstance(document, ContentDocument):
            return
        from palatium_ai.domain.content.content_document import HeadingBlock

        headings = [block for block in document.blocks if isinstance(block, HeadingBlock)]
        with_icon = sum(1 for block in headings if block.icon is not None)
        agent_metrics.record_formatter_icon_coverage(with_icon=with_icon, headings=len(headings))

    def _record_content_lint(self, task_input: FormatterInput, output: AgentOutput) -> None:
        """Measure deterministic defects that are schema-valid but wrong for the user.

        Findings never change the answer: content repair stays in the formatter
        pipeline, so the lint cannot become a second author of the document (050).
        Prose is not logged — only rule ids, severity counts and the task id (020).
        """
        document = output.output
        if not isinstance(document, ContentDocument):
            return
        report = ContentLint.run(document)
        if not report.findings:
            return
        for finding in report.findings:
            agent_metrics.record_content_lint_finding(rule=finding.rule_id, severity=finding.severity)
        logger.warning(
            "formatter.content_lint.findings",
            task_id=str(task_input.task_id),
            error_count=report.error_count,
            warning_count=len(report.findings) - report.error_count,
            rules=sorted({finding.rule_id for finding in report.findings}),
        )

    def _resolve_citations(
        self,
        completion: LLMCompletion,
        *,
        task_id: UUID,
        untrusted_context: str = "",
    ) -> tuple[CitationRef, ...]:
        """Resolve provider citations against the text they annotate (W3a) and keep them (W3b).

        The answer text is never changed here. ``answer_range`` is validated in its own
        coordinate space — the raw provider output — because an offset that is meaningful
        in the answer text is meaningless in a reformatted document. Resolved anchors are
        attached to ``meta.citations`` by the caller, so the UI can show what the model
        actually cited instead of a filename chip inferred from the prose.

        ``source_id`` is bound here from the turn's fence headers (W3b-2): the label the
        model cites is a display name, and only the fence knows which upload produced it.
        An ambiguous label stays unbound — the UI then offers no "show in source" action
        rather than opening a same-named file that may belong to someone else (020).
        """
        if not completion.citations:
            return ()
        report = normalize_citations(completion.citations, answer_text=completion.content)
        for anchor, outcome in report.outcomes:
            agent_metrics.record_citation_resolution(anchor=anchor, outcome=outcome)
        if report.out_of_range or report.unanchored:
            logger.warning(
                "formatter.citations.dropped",
                task_id=str(task_id),
                emitted=report.emitted,
                resolved=len(report.resolved),
                out_of_range=report.out_of_range,
                unanchored=report.unanchored,
            )
        return _bind_source_ids(report.resolved, untrusted_context)

    def _record_shape_verdict(self, task_input: FormatterInput, output: AgentOutput) -> None:
        """Measure whether an explicitly requested form matched the document.

        Acceptance is grounded (A4, ADR-0014): when the turn carries a measurement, the
        gate asks for evidence and sections (``GroundedAnswerPolicy.validate_shape``),
        not for a heading count. Without a measurement there is nothing to verify
        against, so the layout recipe stays the diagnostic it always was.

        Never changes the answer: Pydantic already guarantees a valid document, and the
        content is correct even when the composition differs (ADR 0005). A repair pass
        is deliberately absent: the streamed blocks are already painted, so rewriting
        the document afterwards would replace what the user reads (040 layout shift) —
        the exact invariant this wave establishes. Mismatch stays a metric.
        """
        recipe = ShapeRecipePolicy.resolve(
            shape=task_input.context_packet.response_shape,
            task_kind=task_input.context_packet.task_kind,
        )
        if recipe is None:
            return
        document = output.output
        if not isinstance(document, ContentDocument):
            return
        if task_input.worker_result is not None:
            grounded = GroundedAnswerPolicy.validate_shape(
                document,
                worker_result=task_input.worker_result,
                shape=task_input.context_packet.response_shape,
                task_kind=task_input.context_packet.task_kind,
            )
            verdict_shape, satisfied, reason = grounded.shape, grounded.satisfied, grounded.reason
        else:
            layout = ShapeRecipePolicy.validate(document, recipe)
            verdict_shape, satisfied, reason = layout.shape, layout.satisfied, layout.reason
        agent_metrics.record_response_shape(
            shape=verdict_shape,
            outcome="satisfied" if satisfied else "mismatch",
        )
        if not satisfied:
            logger.info(
                "formatter.response_shape.mismatch",
                task_id=str(task_input.task_id),
                shape=verdict_shape,
                reason=reason,
            )

    def _grounded_document(self, task_input: FormatterInput) -> ContentDocument | None:
        """Deterministic document from measured findings — the non-Markdown fallback (A3).

        A schema failure must not become a free-text rewrite: the prose path is exactly
        where an unanchored sentence can appear. When the measurement allows projection,
        the answer is rendered from findings instead.
        """
        from palatium_ai.application.agents.formatter.grounded_render import (
            measured_confidence,
            render_grounded_document,
        )

        packet = task_input.context_packet
        decision = GroundedAnswerPolicy.decide(
            worker_result=task_input.worker_result,
            task_kind=packet.task_kind,
            grounding=packet.grounding,
            response_shape=packet.response_shape,
            missing=task_input.worker_missing,
        )
        if not decision.renderable or task_input.worker_result is None:
            return None
        return render_grounded_document(
            task_input,
            decision=decision,
            confidence=measured_confidence(task_input.worker_result),
        )

    def _schema_failure_output(
        self,
        *,
        input: AgentInput,
        task_input: FormatterInput,
        user_payload: dict[str, object],
        max_tokens: int,
    ) -> AgentOutput:
        """What the turn owes after a schema attempt could not be repaired (A3).

        Order: the worker's own draft, rendered deterministically; then the grounded
        projection of measured findings; then an honest ``invalid_output`` failure.
        ``_run_legacy`` is deliberately absent — it would spend another model call on a
        free-text rewrite.

        The draft comes first because it *is* the answer: a document-analysis turn whose
        schema attempt broke (provider returned truncated/unbalanced JSON) still has the
        worker's prose, and rendering it introduces no new facts (I11 — the worker is the
        author, the Formatter only lays it out). Grounded projection is the fallback for a
        turn with nothing to lay out: it carries measured quotes but only the sentences
        that happen to match the source verbatim, which is not an answer to "разбери
        файл". Ordering these the other way round produced exactly that: a verdict line
        plus three heading fragments while a 3.9k-char analysis sat unused in the draft.
        """
        draft = fallback_document(task_input, user_payload)
        if draft is not None:
            agent_metrics.record_node_execution(self._config.role, "emit:fallback_deterministic")
            honest = _with_measured_gaps(draft, task_input=task_input)
            logger.warning(
                "formatter.llm_fallback_deterministic",
                task_id=str(input.task_id),
                max_tokens=max_tokens,
                missing=len(task_input.worker_missing),
            )
            emit_content_document(honest)
            # ``partial`` even when the draft itself is complete: the *structured* answer
            # was not produced, and the turn must say so rather than pass as a clean
            # success (honest exit, I7). ``missing[]`` names the measured gaps, if any.
            return AgentOutput(
                task_id=input.task_id,
                status="partial",
                confidence=honest.meta.confidence,
                output=honest,
                error_message=None,
            )
        document = self._grounded_document(task_input)
        if document is None:
            return invalid_output(input=input, task_input=task_input, agent_role=self._config.role)
        emit_content_document(document)
        agent_metrics.record_node_execution(self._config.role, "emit:grounded_schema_failure")
        return AgentOutput(
            task_id=input.task_id,
            status="partial" if document.meta.requires_review else "success",
            confidence=document.meta.confidence,
            output=document,
        )

    def _schema_refusal_output(
        self,
        *,
        input: AgentInput,
        task_input: FormatterInput,
        user_payload: dict[str, object],
        max_tokens: int,
        profile: CompletionProfile,
        exc: LLMRefusalError,
        started: float,
    ) -> AgentOutput:
        """Terminal for a policy refusal: no repair round, no refusal prose (C25).

        Anthropic's structured-output contract requires checking ``stop_reason`` for
        ``refusal``/``max_tokens`` **before** parsing; the harness already raises on the
        typed refusal, so this branch is the formatter's answer to it. Two things are
        deliberately absent: a second call (the same prompt at the same budget is refused
        again — that is a paid round for the same decline) and the refusal body (model
        prose, not the measured render the turn owes — I1/I2/I9). The deterministic
        terminal is the same one ``unsupported`` uses: worker draft → grounded projection
        → honest failure.
        """
        logger.warning(
            "formatter.schema_first.refusal",
            task_id=str(input.task_id),
            finish_reason=exc.finish_reason or "unknown",
            completion_profile=profile,
            max_tokens=max_tokens,
        )
        agent_metrics.record_formatter_schema(path="schema_first", outcome="refusal")
        _log_formatter_completion(
            task_id=input.task_id,
            profile=profile,
            max_tokens=max_tokens,
            completion=None,
            outcome="refusal",
            duration_ms=_elapsed_ms(started),
            refusal_reason=exc.finish_reason,
        )
        return self._schema_failure_output(
            input=input,
            task_input=task_input,
            user_payload=user_payload,
            max_tokens=max_tokens,
        )

    async def _repair_schema_document(
        self,
        *,
        input: AgentInput,
        task_input: FormatterInput,
        messages: list[ChatMessage],
        max_tokens: int,
        invalid_raw: str,
        error: str,
        truncated: bool,
        profile: CompletionProfile,
    ) -> tuple[ContentDocument, tuple[CitationRef, ...]] | None:
        """One repair on the same ``ContentDocument`` schema; ``None`` when it fails again.

        The provider still enforces ``json_schema`` (I9): the repair is a second attempt
        at the same contract, not a downgrade to ``text``/``json_object``. A length stop
        doubles the budget (:func:`repair_max_tokens`), because the answer was larger
        than the profile estimate — re-asking at the same ceiling would truncate again.
        An empty raw attempt carries nothing to correct, so it is not sent back at all.
        """
        from palatium_ai.application.agents.formatter.prompts import FORMATTER_SCHEMA_JSON_REPAIR_PROMPT
        from palatium_ai.application.agents.formatter.repair import hop_skip_repairs

        if not invalid_raw.strip() or hop_skip_repairs():
            return None
        if turn_expired():
            # C23: the turn is out of time — a repair would start a fourth network round
            # after two already failed. The caller falls back on the deterministic path,
            # so the user still gets an answer; the skip is counted, not silent.
            note_deadline_hit()
            agent_metrics.record_node_execution(self._config.role, "schema_repair:deadline")
            return None

        repair_messages = [
            *messages,
            ChatMessage(role="assistant", content=invalid_raw),
            ChatMessage(role="user", content=FORMATTER_SCHEMA_JSON_REPAIR_PROMPT.format(error=error)),
        ]
        repair_tokens = repair_max_tokens(max_tokens, truncated=truncated)
        completion: LLMCompletion | None = None
        started = perf_counter()
        count_llm_call()
        try:
            completion = await self._harness.call_llm(
                self._config,
                repair_messages,
                response_format="json_schema",
                response_model=ContentDocument,
                max_tokens=repair_tokens,
                verbosity=VerbosityPolicy.to_api_verbosity(VerbosityPolicy.for_transformation(task_input.transformation)),
            )
            citations = self._resolve_citations(
                completion,
                task_id=input.task_id,
                untrusted_context=task_input.context_packet.untrusted_context,
            )
            document = parse_formatter_document(completion.content)
        except BudgetExhaustedError:
            raise
        except LLMRefusalError as exc:
            # C25: the repair itself was refused. The first attempt already failed on its
            # own defect; a refused repair cannot be corrected by asking again, so this is
            # a named terminal (`repair_refused`), not a schema failure (`repair_failed`).
            agent_metrics.record_node_execution(self._config.role, "schema_repair:refused")
            _log_formatter_completion(
                task_id=input.task_id,
                profile=profile,
                max_tokens=repair_tokens,
                completion=None,
                outcome="repair_refused",
                duration_ms=_elapsed_ms(started),
                refusal_reason=exc.finish_reason,
            )
            return None
        except StructuredOutputUnsupportedError, ValidationError, LLMJSONError:
            agent_metrics.record_node_execution(self._config.role, "schema_repair:failed")
            _log_formatter_completion(
                task_id=input.task_id,
                profile=profile,
                max_tokens=repair_tokens,
                completion=completion,
                outcome="repair_failed",
                duration_ms=_elapsed_ms(started) if completion is not None else None,
            )
            return None
        agent_metrics.record_node_execution(self._config.role, "schema_repair:ok")
        _log_formatter_completion(
            task_id=input.task_id,
            profile=profile,
            max_tokens=repair_tokens,
            completion=completion,
            outcome="repaired",
            duration_ms=_elapsed_ms(started),
        )
        return document, citations

    async def _run_schema_first(self, input: AgentInput, task_input: FormatterInput) -> AgentOutput:
        """Provider-enforced ContentDocument json_schema; legacy Markdown is the fallback.

        Default path streams: every closed block paints immediately
        (``structured_incremental``). With ``FORMATTER_SHAPE_PRECHECK`` and an
        explicit ``response_shape``, generation is buffered instead — mismatch may
        regenerate once **before** the first ``block_delta`` (response-shapes §8).
        """
        recipe = ShapeRecipePolicy.resolve(
            shape=task_input.context_packet.response_shape,
            task_kind=task_input.context_packet.task_kind,
        )
        if resolve_style_hint(task_input) == "social_reply":
            # A spoken reply has no sections, tables or cards: the typed contract only
            # invites the model to fill ``title``/``actions`` by habit — the actions are
            # then dropped by ``gate_document_actions`` (``formatter.hitl.action_dropped``)
            # and the title trips ``MetaAnswerPolicy`` into swapping the answer for a
            # template (live 2026-11-30). Plain GFM text streams the same words the
            # ``result`` event carries, which is what a greeting needs (040/I9: no
            # structured output is produced, so no schema is bypassed).
            agent_metrics.record_formatter_schema(path="schema_first", outcome="social_plaintext")
            logger.info(
                "formatter.schema_first.social_plaintext",
                task_id=str(input.task_id),
                task_kind=task_input.context_packet.task_kind,
            )
            return await self._run_legacy(input, task_input)
        if self._shape_precheck and recipe is not None:
            return await self._run_schema_first_prechecked(input, task_input, recipe=recipe)
        return await self._run_schema_first_streaming(input, task_input)

    def _schema_first_messages(
        self, input: AgentInput, task_input: FormatterInput
    ) -> tuple[list[ChatMessage], dict[str, object], str, int, CompletionProfile]:
        """Shared prompt assembly for schema_first stream and precheck paths."""
        user_payload = build_formatter_user_payload(task_input)
        user_message = build_formatter_user_message(user_payload)
        messages = list(
            PromptAssemblyPolicy.assemble(
                build_formatter_prompt_parts(
                    task_input,
                    system_identity=formatter_schema_prompt(spoken=resolve_style_hint(task_input) == "social_reply"),
                    project_agents_md=input.context.get("project_agents_md", ""),
                    user_content=user_message,
                    document_parts=input.document_parts,
                )
            ).messages
        )
        style_hint = user_payload.get("style_hint")
        profile = resolve_completion_profile(
            shape=task_input.context_packet.response_shape,
            task_kind=task_input.context_packet.task_kind,
            style_hint=str(style_hint) if isinstance(style_hint, str) else None,
            capabilities=task_input.context_packet.candidate_capabilities,
        )
        max_tokens = formatter_max_tokens(profile=profile)
        return messages, user_payload, user_message, max_tokens, profile

    async def _run_schema_first_streaming(self, input: AgentInput, task_input: FormatterInput) -> AgentOutput:
        """Paint closed blocks as the provider streams JSON (layout_shift=0)."""
        messages, user_payload, user_message, max_tokens, profile = self._schema_first_messages(input, task_input)
        scanner = PartialDocumentScanner()
        # Trust notices before the first token — the guarantee is the turn's state, not the
        # model's output, and the final document repeats them at the same indexes (I21).
        index_offset = _paint_turn_notices_before_stream(task_input)
        painted_prose = False

        def _on_delta(chunk: str) -> None:
            nonlocal painted_prose
            painted_prose = _paint_partial_frames(
                scanner.feed(chunk),
                painted_prose=painted_prose,
                index_offset=index_offset,
            )

        invalid_raw = ""
        completion: LLMCompletion | None = None
        started = perf_counter()
        count_llm_call()
        try:
            completion = await self._harness.call_llm_stream(
                self._config,
                messages,
                response_format="json_schema",
                response_model=ContentDocument,
                max_tokens=max_tokens,
                on_delta=_on_delta,
                verbosity=VerbosityPolicy.to_api_verbosity(VerbosityPolicy.for_transformation(task_input.transformation)),
            )
            invalid_raw = completion.content
            _paint_partial_frames(scanner.pending(), painted_prose=painted_prose, index_offset=index_offset)
            citations = self._resolve_citations(
                completion,
                task_id=input.task_id,
                untrusted_context=task_input.context_packet.untrusted_context,
            )
            document = parse_formatter_document(completion.content)
            _log_formatter_completion(
                task_id=input.task_id,
                profile=profile,
                max_tokens=max_tokens,
                completion=completion,
                outcome="valid",
                duration_ms=_elapsed_ms(started),
            )
        except StructuredOutputUnsupportedError:
            logger.warning("formatter.schema_first.unsupported", task_id=str(input.task_id))
            agent_metrics.record_formatter_schema(path="schema_first", outcome="unsupported")
            # I9/I18 + owner decision 2026-11-21: a provider that cannot enforce
            # ``json_schema`` gets NO text fallback. The answer is rendered from what is
            # already proven (worker draft / measured findings), never re-authored as
            # free prose nobody validated. ``legacy`` stays an explicit config contract.
            _log_formatter_completion(
                task_id=input.task_id,
                profile=profile,
                max_tokens=max_tokens,
                completion=completion,
                outcome="unsupported",
            )
            return self._schema_failure_output(
                input=input,
                task_input=task_input,
                user_payload=user_payload,
                max_tokens=max_tokens,
            )
        except LLMRefusalError as exc:
            # C25: the provider's stop reason said "refusal" — a policy decline, not a
            # schema defect. Checked by the harness before parsing, so the refusal body
            # never became a document and never entered the repair loop.
            return self._schema_refusal_output(
                input=input,
                task_input=task_input,
                user_payload=user_payload,
                max_tokens=max_tokens,
                profile=profile,
                exc=exc,
                started=started,
            )
        except (ValidationError, LLMJSONError) as exc:
            error = compact_validation_error(exc)
            # A length stop is a *typed* outcome, not a JSON defect: the provider did
            # what it was told at the ceiling. Bucketing it as ``invalid`` is how the
            # 2026-11-20 truncation hid for a day (ADR-0015).
            incomplete = completion is not None and completion_outcome(completion.finish_reason) == "incomplete"
            logger.warning(
                "formatter.schema_first.incomplete" if incomplete else "formatter.schema_first.invalid_json",
                task_id=str(input.task_id),
                error=error,
                finish_reason=(completion.finish_reason if completion is not None else None) or "unknown",
                completion_tokens=completion.usage.completion_tokens if completion is not None else 0,
                max_tokens=max_tokens,
                completion_profile=profile,
            )
            agent_metrics.record_formatter_schema(path="schema_first", outcome="incomplete" if incomplete else "invalid")
            _log_formatter_completion(
                task_id=input.task_id,
                profile=profile,
                max_tokens=max_tokens,
                completion=completion,
                outcome="incomplete" if incomplete else "invalid",
                duration_ms=_elapsed_ms(started) if completion is not None else None,
            )
            # A3: one repair on the same schema, then a deterministic answer. Falling back
            # to the Markdown path would be a second writer and a free-text answer (I9/I11).
            repaired = await self._repair_schema_document(
                input=input,
                task_input=task_input,
                messages=messages,
                max_tokens=max_tokens,
                invalid_raw=invalid_raw,
                error=error,
                truncated=incomplete,
                profile=profile,
            )
            if repaired is None:
                return self._schema_failure_output(
                    input=input,
                    task_input=task_input,
                    user_payload=user_payload,
                    max_tokens=max_tokens,
                )
            document, citations = repaired
        except BudgetExhaustedError:
            raise
        except Exception:
            logger.exception("formatter schema_first generation failed", task_id=str(input.task_id))
            agent_metrics.record_error(self._config.role, "schema_first_llm_stage_failure")
            return failure_or_fallback(
                input=input,
                task_input=task_input,
                user_payload=user_payload,
                max_tokens=max_tokens,
                agent_role=self._config.role,
            )

        if not document.blocks and str(user_payload.get("final_text") or "").strip():
            # The schema permits an empty `blocks` (and the provider does not enforce
            # `required`), so the model can silently drop a non-empty answer. A3: render
            # deterministically from the measurement/draft — no second LLM pass.
            logger.warning("formatter.schema_first.empty_blocks", task_id=str(input.task_id))
            agent_metrics.record_formatter_schema(path="schema_first", outcome="empty_blocks")
            return self._schema_failure_output(
                input=input,
                task_input=task_input,
                user_payload=user_payload,
                max_tokens=max_tokens,
            )

        document = align_formatter_meta(document, task_input)
        if citations:
            # Attached after validation, never emitted by the model: blocks are already
            # painted, and meta does not change layout (W1 invariant).
            document = document.model_copy(update={"meta": document.meta.model_copy(update={"citations": citations})})
        # Upsert typed preview to the aligned document before ``result`` so lead-heading
        # fill / Attribution rewrites do not snap chrome when the bubble remounts (040).
        emit_content_document(document)
        agent_metrics.record_formatter_schema(path="schema_first", outcome="valid")
        logger.info(
            "formatter.llm_path",
            formatter_mode="schema_first",
            task_id=str(input.task_id),
            max_tokens=max_tokens,
            final_text_chars=len(str(user_payload.get("final_text") or "")),
            user_payload_chars=len(user_message),
            style_hint=user_payload.get("style_hint"),
            **formatter_attachment_stats(task_input, user_payload),
        )
        status: Literal["success", "partial"] = "partial" if task_input.requires_review else "success"
        return AgentOutput(
            task_id=input.task_id,
            status=status,
            confidence=document.meta.confidence,
            output=document,
        )

    async def _run_schema_first_prechecked(
        self,
        input: AgentInput,
        task_input: FormatterInput,
        *,
        recipe: ShapeRecipe,
    ) -> AgentOutput:
        """Buffer → validate shape → optional one regenerate → emit (no mid-stream paint)."""
        messages, user_payload, user_message, max_tokens, profile = self._schema_first_messages(input, task_input)

        first = await self._generate_schema_document_buffered(
            input=input,
            task_input=task_input,
            messages=messages,
            user_payload=user_payload,
            max_tokens=max_tokens,
            profile=profile,
        )
        if isinstance(first, AgentOutput):
            return first
        document, citations = first
        document = self._attach_schema_citations(document, citations, task_input=task_input)

        verdict = ShapeRecipePolicy.validate(document, recipe)
        if verdict.satisfied:
            agent_metrics.record_response_shape(shape=verdict.shape, outcome="precheck_ok")
        else:
            agent_metrics.record_response_shape(shape=verdict.shape, outcome="precheck_mismatch")
            logger.info(
                "formatter.response_shape.precheck_regenerate",
                task_id=str(input.task_id),
                shape=verdict.shape,
                reason=verdict.reason,
            )
            second = await self._generate_schema_document_buffered(
                input=input,
                task_input=task_input,
                messages=messages,
                user_payload=user_payload,
                max_tokens=max_tokens,
                profile=profile,
            )
            if isinstance(second, AgentOutput):
                # Legacy/fallback already painted — do not emit the mismatched first doc.
                return second
            document, citations = second
            document = self._attach_schema_citations(document, citations, task_input=task_input)
            agent_metrics.record_response_shape(shape=recipe.shape, outcome="precheck_regenerated")

        emit_content_document(document)
        agent_metrics.record_formatter_schema(path="schema_first", outcome="valid")
        logger.info(
            "formatter.llm_path",
            formatter_mode="schema_first_precheck",
            task_id=str(input.task_id),
            max_tokens=max_tokens,
            final_text_chars=len(str(user_payload.get("final_text") or "")),
            user_payload_chars=len(user_message),
            style_hint=user_payload.get("style_hint"),
            **formatter_attachment_stats(task_input, user_payload),
        )
        status: Literal["success", "partial"] = "partial" if task_input.requires_review else "success"
        return AgentOutput(
            task_id=input.task_id,
            status=status,
            confidence=document.meta.confidence,
            output=document,
        )

    def _attach_schema_citations(
        self,
        document: ContentDocument,
        citations: tuple[CitationRef, ...],
        *,
        task_input: FormatterInput,
    ) -> ContentDocument:
        aligned = align_formatter_meta(document, task_input)
        if not citations:
            return aligned
        return aligned.model_copy(update={"meta": aligned.meta.model_copy(update={"citations": citations})})

    async def _generate_schema_document_buffered(
        self,
        *,
        input: AgentInput,
        task_input: FormatterInput,
        messages: list[ChatMessage],
        user_payload: dict[str, object],
        max_tokens: int,
        profile: CompletionProfile,
    ) -> tuple[ContentDocument, tuple[CitationRef, ...]] | AgentOutput:
        """One non-streaming schema_first generation; fallbacks return AgentOutput."""
        invalid_raw = ""
        completion: LLMCompletion | None = None
        started = perf_counter()
        count_llm_call()
        try:
            completion = await self._harness.call_llm(
                self._config,
                messages,
                response_format="json_schema",
                response_model=ContentDocument,
                max_tokens=max_tokens,
                verbosity=VerbosityPolicy.to_api_verbosity(VerbosityPolicy.for_transformation(task_input.transformation)),
            )
            invalid_raw = completion.content
            citations = self._resolve_citations(
                completion,
                task_id=input.task_id,
                untrusted_context=task_input.context_packet.untrusted_context,
            )
            document = parse_formatter_document(completion.content)
            _log_formatter_completion(
                task_id=input.task_id,
                profile=profile,
                max_tokens=max_tokens,
                completion=completion,
                outcome="valid",
                duration_ms=_elapsed_ms(started),
            )
        except StructuredOutputUnsupportedError:
            logger.warning("formatter.schema_first.unsupported", task_id=str(input.task_id))
            agent_metrics.record_formatter_schema(path="schema_first", outcome="unsupported")
            _log_formatter_completion(
                task_id=input.task_id,
                profile=profile,
                max_tokens=max_tokens,
                completion=completion,
                outcome="unsupported",
            )
            # I9/I18: no text fallback on a provider refusal (owner decision 2026-11-21).
            return self._schema_failure_output(
                input=input,
                task_input=task_input,
                user_payload=user_payload,
                max_tokens=max_tokens,
            )
        except LLMRefusalError as exc:
            # C25: buffered schema path — same terminal as the streaming one: no repair,
            # no refusal prose, deterministic render from what is already proven.
            return self._schema_refusal_output(
                input=input,
                task_input=task_input,
                user_payload=user_payload,
                max_tokens=max_tokens,
                profile=profile,
                exc=exc,
                started=started,
            )
        except (ValidationError, LLMJSONError) as exc:
            error = compact_validation_error(exc)
            incomplete = completion is not None and completion_outcome(completion.finish_reason) == "incomplete"
            logger.warning(
                "formatter.schema_first.incomplete" if incomplete else "formatter.schema_first.invalid_json",
                task_id=str(input.task_id),
                error=error,
                finish_reason=(completion.finish_reason if completion is not None else None) or "unknown",
                completion_tokens=completion.usage.completion_tokens if completion is not None else 0,
                max_tokens=max_tokens,
                completion_profile=profile,
            )
            agent_metrics.record_formatter_schema(path="schema_first", outcome="incomplete" if incomplete else "invalid")
            _log_formatter_completion(
                task_id=input.task_id,
                profile=profile,
                max_tokens=max_tokens,
                completion=completion,
                outcome="incomplete" if incomplete else "invalid",
                duration_ms=_elapsed_ms(started) if completion is not None else None,
            )
            # A3: one repair on the same schema, never a Markdown downgrade (I9/I11).
            repaired = await self._repair_schema_document(
                input=input,
                task_input=task_input,
                messages=messages,
                max_tokens=max_tokens,
                invalid_raw=invalid_raw,
                error=error,
                truncated=incomplete,
                profile=profile,
            )
            if repaired is None:
                return self._schema_failure_output(
                    input=input,
                    task_input=task_input,
                    user_payload=user_payload,
                    max_tokens=max_tokens,
                )
            document, citations = repaired
        except BudgetExhaustedError:
            raise
        except Exception:
            logger.exception("formatter schema_first generation failed", task_id=str(input.task_id))
            agent_metrics.record_error(self._config.role, "schema_first_llm_stage_failure")
            return failure_or_fallback(
                input=input,
                task_input=task_input,
                user_payload=user_payload,
                max_tokens=max_tokens,
                agent_role=self._config.role,
            )

        if not document.blocks and str(user_payload.get("final_text") or "").strip():
            logger.warning("formatter.schema_first.empty_blocks", task_id=str(input.task_id))
            agent_metrics.record_formatter_schema(path="schema_first", outcome="empty_blocks")
            return self._schema_failure_output(
                input=input,
                task_input=task_input,
                user_payload=user_payload,
                max_tokens=max_tokens,
            )
        return document, citations

    async def _run_legacy(
        self,
        input: AgentInput,
        task_input: FormatterInput,
        *,
        mute_stream: bool = False,
    ) -> AgentOutput:
        """GFM Markdown stream → parse → align meta → optional locale repair.

        ``mute_stream`` buffers the legacy rebuild when a typed preview is already
        on screen (schema_first fallback): streaming Markdown would snap the UI
        off BlockRenderer (040). The final ``result`` still carries the document.
        """
        user_payload = build_formatter_user_payload(task_input)
        user_message = build_formatter_user_message(user_payload)
        messages = list(
            PromptAssemblyPolicy.assemble(
                build_formatter_prompt_parts(
                    task_input,
                    system_identity=formatter_system_prompt(spoken=resolve_style_hint(task_input) == "social_reply"),
                    project_agents_md=input.context.get("project_agents_md", ""),
                    user_content=user_message,
                    document_parts=input.document_parts,
                )
            ).messages
        )
        style_hint = user_payload.get("style_hint")
        profile = resolve_completion_profile(
            shape=task_input.context_packet.response_shape,
            task_kind=task_input.context_packet.task_kind,
            style_hint=str(style_hint) if isinstance(style_hint, str) else None,
            capabilities=task_input.context_packet.candidate_capabilities,
        )
        max_tokens = formatter_max_tokens(profile=profile)

        if not mute_stream:
            _paint_turn_notices_before_stream(task_input)

        started = perf_counter()
        try:
            document, completion = await generate_document(
                harness=self._harness,
                config=self._config,
                messages=messages,
                task_input=task_input,
                max_tokens=max_tokens,
                worker_summary=task_input.worker_summary or "",
                agent_role=self._config.role,
                allow_worker_fallback=task_input.allow_worker_fallback,
                mute_stream=mute_stream,
            )
            document = align_formatter_meta(document, task_input)
            document = await maybe_repair_locale_gated(
                harness=self._harness,
                config=self._config,
                messages=messages,
                document=document,
                task_input=task_input,
                max_tokens=max_tokens,
                agent_role=self._config.role,
            )
            citations = self._resolve_citations(
                completion,
                task_id=input.task_id,
                untrusted_context=task_input.context_packet.untrusted_context,
            )
            _log_formatter_completion(
                task_id=input.task_id,
                profile=profile,
                max_tokens=max_tokens,
                completion=completion,
                outcome="valid",
                duration_ms=_elapsed_ms(started),
            )
            if citations:
                document = document.model_copy(update={"meta": document.meta.model_copy(update={"citations": citations})})
        except LLMRefusalError as exc:
            # C25 on the Markdown path too: a refusal body is prose, not a document. It
            # would parse as a "valid" text answer and be published as ours, so the turn
            # renders the proven draft instead and no repair call is spent.
            logger.warning(
                "formatter.legacy.refusal",
                task_id=str(input.task_id),
                finish_reason=exc.finish_reason or "unknown",
                completion_profile=profile,
            )
            agent_metrics.record_formatter_schema(path="legacy_markdown", outcome="refusal")
            _log_formatter_completion(
                task_id=input.task_id,
                profile=profile,
                max_tokens=max_tokens,
                completion=None,
                outcome="refusal",
                duration_ms=_elapsed_ms(started),
                refusal_reason=exc.finish_reason,
            )
            return failure_or_fallback(
                input=input,
                task_input=task_input,
                user_payload=user_payload,
                max_tokens=max_tokens,
                agent_role=self._config.role,
            )
        except PARSE_ERRORS as parse_exc:
            # Repair exhausted. Worker draft may still render deterministically.
            # Prefer graceful degradation over empty document + review flag.
            logger.warning(
                "formatter.parse_errors_falling_back_to_deterministic",
                task_id=str(input.task_id),
                error=str(parse_exc)[:300],
            )
            agent_metrics.record_node_execution(self._config.role, "emit:fallback_after_parse_errors")
            agent_metrics.record_formatter_schema(path="legacy_markdown", outcome="fallback")
            return failure_or_fallback(
                input=input,
                task_input=task_input,
                user_payload=user_payload,
                max_tokens=max_tokens,
                agent_role=self._config.role,
            )
        except BudgetExhaustedError:
            raise
        except Exception:
            logger.exception("formatter document generation failed", task_id=str(input.task_id))
            agent_metrics.record_error(self._config.role, "llm_stage_failure")
            return failure_or_fallback(
                input=input,
                task_input=task_input,
                user_payload=user_payload,
                max_tokens=max_tokens,
                agent_role=self._config.role,
            )

        agent_metrics.record_node_execution(self._config.role, "emit:llm")
        agent_metrics.record_formatter_schema(path="legacy_markdown", outcome="valid")
        logger.info(
            "formatter.llm_path",
            formatter_mode="llm_markdown",
            task_id=str(input.task_id),
            max_tokens=max_tokens,
            final_text_chars=len(str(user_payload.get("final_text") or "")),
            user_payload_chars=len(user_message),
            style_hint=user_payload.get("style_hint"),
            **formatter_attachment_stats(task_input, user_payload),
        )
        status: Literal["success", "partial"] = "partial" if task_input.requires_review else "success"
        return AgentOutput(
            task_id=input.task_id,
            status=status,
            confidence=document.meta.confidence,
            output=document,
        )

    async def verify(self, output: AgentOutput) -> bool:
        if not isinstance(output.output, ContentDocument):
            return False
        return ReplyLocalePolicy.prose_matches_locale(
            ReplyLocalePolicy.document_prose(output.output),
            output.output.locale,
        )


def _bind_source_ids(citations: tuple[CitationRef, ...], untrusted_context: str) -> tuple[CitationRef, ...]:
    """Attach ``source_id`` where the fence headers name exactly one upload.

    The mapping is built by the same rule that builds the visible chips, so a chip
    always opens the file it names; a label that stays ambiguous is left unbound.
    """
    by_label = attachment_ids_by_label(untrusted_context)
    if not by_label:
        return citations
    bound: list[CitationRef] = []
    for citation in citations:
        attachment_id = by_label.get(citation.source_ref)
        bound.append(citation if attachment_id is None else citation.model_copy(update={"source_id": attachment_id}))
    return tuple(bound)
