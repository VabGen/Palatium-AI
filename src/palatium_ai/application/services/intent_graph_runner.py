# src/palatium_ai/application/services/intent_graph_runner.py

"""LangGraph invoke + formatted-state finalization for IntentService."""

from __future__ import annotations

import asyncio
import contextlib

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

from palatium_ai.application.orchestration.policy import shipped_policy_version
from palatium_ai.application.orchestration.run_config import build_graph_run_config
from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.application.services.document_export_service import ExportFormatUnavailableError
from palatium_ai.application.services.intent_turn_helpers import (
    FinalizedTurn,
    assistant_turn_content,
    assistant_turn_payload,
    enqueue_turn_extract,
    response_preview,
    turn_revision,
    write_audit,
)
from palatium_ai.application.services.memory_recall import recall_for_thread
from palatium_ai.application.services.memory_write_service import MemoryWriteService
from palatium_ai.application.services.task_state_service import project_task_state
from palatium_ai.application.services.turn_budget_guard import turn_budget_slot
from palatium_ai.application.services.turn_link_allowlist import turn_link_allowlist
from palatium_ai.application.services.turn_persistence import is_turn_persistence_suppressed
from palatium_ai.application.services.turn_reasoning_audit import turn_reasoning_fields
from palatium_ai.application.services.turn_recall_context import TurnRecallContext, turn_recall_context
from palatium_ai.application.services.turn_sse_bridge import TurnSseBridge, get_turn_sse_bridge
from palatium_ai.application.services.turn_state_service import TurnStateService, resolution_to_documents
from palatium_ai.application.services.turn_state_session_repo import project_turn_state
from palatium_ai.core.logging import get_logger
from palatium_ai.core.logging.context import bind_log_context, bind_turn_log_context
from palatium_ai.core.observability.gen_ai import turn_span
from palatium_ai.core.observability.hop_timings import turn_hop_timings
from palatium_ai.core.observability.llm_negotiation import turn_llm_negotiation
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.observability.tool_selection_trace import (
    tool_selection_trace_fields,
    tool_selection_trace_scope,
)
from palatium_ai.core.observability.trace_context import resolve_trace_id
from palatium_ai.core.observability.turn_tokens import turn_token_usage
from palatium_ai.core.observability.turn_tool_ledger import turn_tool_ledger_scope
from palatium_ai.core.observability.turn_trace import (
    build_turn_trace,
    emit_turn_trace,
    resolve_stop_reason,
    resolve_topic_verdict,
)
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.agents.intent import IntentTaskResult
from palatium_ai.domain.attachments.context import AttachmentTurnContext
from palatium_ai.domain.attachments.errors import AttachmentError
from palatium_ai.domain.content import ContentDocument, DocumentMeta, HeadingBlock, ParagraphBlock
from palatium_ai.domain.hitl.file_choice import FileChoiceCardPolicy
from palatium_ai.domain.llm.models import DocumentPart, ImagePart
from palatium_ai.domain.memory.budget import MemoryPromptBudget
from palatium_ai.domain.memory.turns import DialogTurnWindow
from palatium_ai.domain.policies.address_preference import AddressPreferencePolicy
from palatium_ai.domain.policies.extract_admission import ExtractAdmissionPolicy
from palatium_ai.domain.policies.file_reference import FileReferencePolicy, FileReferenceResolution
from palatium_ai.domain.policies.link_safety import LinkAllowlist, ProseMode
from palatium_ai.domain.policies.locale import ReplyLocalePolicy
from palatium_ai.domain.policies.repeat import RepeatGuard, fingerprint_answer
from palatium_ai.domain.policies.slot_answer import SlotAnswer, SlotAnswerPolicy
from palatium_ai.domain.policies.types import ComposerMode
from palatium_ai.domain.sessions.context_privacy import session_user_text_preview
from palatium_ai.domain.turn.state import TurnState
from palatium_ai.domain.turn.task_state import TaskStatePolicy

if TYPE_CHECKING:
    from langgraph.graph.state import CompiledStateGraph

    from palatium_ai.application.services.answer_export_service import AnswerExportService
    from palatium_ai.application.services.attachment_reference_resolver import (
        AttachmentReferenceResolver,
    )
    from palatium_ai.application.services.cost_budget import CostBudgetService
    from palatium_ai.application.services.memory_extract import MemoryExtractService
    from palatium_ai.application.services.session_scratchpad import SessionScratchpadService
    from palatium_ai.application.services.session_service import SessionService
    from palatium_ai.application.services.vision_images import VisionImageService
    from palatium_ai.domain.graph.write_port import GraphWritePort
    from palatium_ai.domain.memory.ports import DialogTurnStore, MemoryPort
    from palatium_ai.domain.memory.scratchpad import SessionScratchpad

logger = get_logger(__name__)

_DEFAULT_DIALOG_WINDOW = 12

AttachHitlCards = Callable[..., Awaitable[FormatterTaskResult]]


def _with_turn_ids(raw: dict[str, Any], *, task_id: str, thread_id: str) -> dict[str, Any]:
    return {**raw, "task_id": task_id, "thread_id": thread_id}


def _dialog_pairs(state: AgentGraphState) -> tuple[tuple[str, str], ...]:
    """(ask, answer) pairs of the thread before this turn — empty when the window is unknown."""
    window = state.get("dialog_window")
    if not isinstance(window, DialogTurnWindow):
        return ()
    return window.answer_pairs()


def _repeat_answer_document(state: AgentGraphState, *, locale: str) -> ContentDocument | None:
    """The admission the fuse replaces a repeated answer with — a machine reason, not an ask."""
    from palatium_ai.application.agents.formatter.messages import localized_message
    from palatium_ai.domain.content.content_document import DocumentMeta, ParagraphBlock

    text = localized_message(locale, "repeat_suppressed", user_text=str(state.get("user_text") or ""))
    if not text:
        # No copy for this locale is a defect: keep the original answer rather than paint
        # an empty card (I7). The log line already reported the repeat.
        logger.error("answer.repeat_no_copy", locale=locale)
        return None
    return ContentDocument(
        schema_version=1,
        locale=locale,
        title=None,
        blocks=(ParagraphBlock(type="paragraph", text=text),),
        actions=(),
        meta=DocumentMeta(
            # The turn admits it did not answer: zero confidence is the measurement, not a mood.
            confidence=0.0,
            requires_review=False,
            source_refs=(),
            interaction="none",
        ),
    )


def _answer_is_composed(state: AgentGraphState, result: FormatterTaskResult) -> bool:
    """True when this text was authored for the dialog, not rendered by a stateless path.

    The repeat fuse was built for the deterministic rows: a card or a shipped line that
    re-renders verbatim is a turn that failed to advance. A worker draft or a composed
    writer answer is different — it was authored with the dialog in view, and it is
    already on screen. Replacing it with the admission is the post-stream swap of a real
    answer the owner reported on 2026-11-25; the fuse still replaces the stateless class.

        Typed state decides, never the text: a deterministic row (``row.writer is None``), a
    clarification turn or a result that already carries a machine error is not composed.
    Social is always composed (ADR 0020) — ``renders_deterministic_social`` is never true.
    """
    if (result.error or "").strip():
        return False
    if state.get("requires_clarification") or state.get("refusal_reason"):
        return False
    from palatium_ai.application.orchestration import (
        selectors as orch_selectors,
        writer as answer_writer,
    )

    row = orch_selectors.turn_policy(state)
    if row is None or row.writer is None:
        return False
    return not answer_writer.renders_deterministic_social(state)


async def _drain_sse_bridge(
    bridge: TurnSseBridge,
    *,
    task_id: str,
    thread_id: str,
) -> AsyncIterator[dict[str, Any]]:
    """Flush any SSE events left in the bridge after the graph stream ends."""
    while True:
        try:
            raw = bridge.queue.get_nowait()
        except asyncio.QueueEmpty:
            return
        yield _with_turn_ids(raw, task_id=task_id, thread_id=thread_id)


def _cancel_pending_tasks(*tasks: asyncio.Task[Any] | None) -> None:
    for task in tasks:
        if task is not None and not task.done():
            task.cancel()


def _with_staged_mutation_card(
    final_state: AgentGraphState,
    formatted: FormatterTaskResult | None,
) -> FormatterTaskResult | None:
    """Carry the memory gate's approval card into the turn's final document.

    A mixed ask (command + question) stages the card and then runs the normal pipeline,
    whose Formatter replaces ``formatted``. The card is the only path to the side
    effect, so it must survive that overwrite (060, 020); if the pipeline produced
    nothing, the gate's preview is still a better answer than a "graph produced no
    result" failure. Cards already present are not duplicated (idempotent finalize).
    """
    staged = final_state.get("memory_mutation_result")
    if not isinstance(staged, FormatterTaskResult) or not staged.hitl_cards:
        return formatted
    if not isinstance(formatted, FormatterTaskResult):
        return staged
    known = {card.card_id for card in formatted.hitl_cards}
    if all(card.card_id in known for card in staged.hitl_cards):
        return formatted
    return formatted.model_copy(
        update={
            "hitl_cards": (*staged.hitl_cards, *formatted.hitl_cards),
            "requires_review": True,
        }
    )


def _answer_path_for_turn(
    final_state: AgentGraphState,
    formatted: FormatterTaskResult,
) -> str:
    """Map a finished turn onto the closed ``palatium_answer_path_total`` label set.

    Prefer the typed ``answer_path`` stamp set by the emitting node; fall back to
    structural state so a missed stamp still lands in a closed bucket (040).
    """
    stamped = str(final_state.get("answer_path") or "").strip()
    if stamped:
        return stamped
    if final_state.get("budget_exhausted"):
        return "budget_exhausted"
    if final_state.get("requires_clarification") and final_state.get("clarification_reason"):
        return "clarification"
    role = (formatted.agent_role or "").strip()
    if role == "identity_reply":
        raw = final_state.get("profile_slot_answer")
        if isinstance(raw, dict) and raw.get("slot"):
            return "profile_slot_answer"
        return "identity_reply"
    staged = final_state.get("memory_mutation_result")
    if isinstance(staged, FormatterTaskResult) and staged is formatted:
        return "memory_mutation"
    if str(final_state.get("presentation_owner") or "") == "worker":
        return "worker_writer"
    return "formatter_llm"


class IntentGraphRunner:
    """Runs the agent graph and finalizes successful formatted turns."""

    def __init__(
        self,
        graph: CompiledStateGraph[AgentGraphState],
        *,
        session_service: SessionService,
        cost_budget: CostBudgetService,
        dialog_turn_store: DialogTurnStore | None = None,
        memory_port: MemoryPort | None = None,
        consolidation: MemoryExtractService | None = None,
        scratchpad: SessionScratchpadService | None = None,
        dialog_window_size: int = _DEFAULT_DIALOG_WINDOW,
        recall_min_confidence: float = 0.7,
        recall_max_items: int = 4,
        recall_max_chars: int = 800,
        contextualizer_dialog_max_chars: int = 6000,
        worker_summary_max_chars: int = 4000,
        mcp_tool_output_max_chars: int = 3000,
        turn_hop_budget_ms: int = 15_000,
        graph_write: GraphWritePort | None = None,
        file_reference_resolver: AttachmentReferenceResolver | None = None,
        vision_images: VisionImageService | None = None,
        origin_ceiling: bool = True,
        link_prose_mode: ProseMode = "enforce",
        answer_exporter: AnswerExportService | None = None,
    ) -> None:
        self._graph = graph
        self._session_service = session_service
        self._cost_budget = cost_budget
        self._dialog_turn_store = dialog_turn_store
        self._memory_port = memory_port
        self._consolidation = consolidation
        self._scratchpad = scratchpad
        self._dialog_window_size = dialog_window_size
        self._recall_min_confidence = recall_min_confidence
        self._recall_max_items = recall_max_items
        self._recall_max_chars = recall_max_chars
        self._contextualizer_dialog_max_chars = contextualizer_dialog_max_chars
        self._worker_summary_max_chars = worker_summary_max_chars
        self._mcp_tool_output_max_chars = mcp_tool_output_max_chars
        self._turn_hop_budget_ms = turn_hop_budget_ms
        self._graph_write = graph_write
        self._file_reference_resolver = file_reference_resolver
        self._vision_images = vision_images
        self._origin_ceiling = origin_ceiling
        self._answer_exporter = answer_exporter
        # V2/D1: bound per turn together with the allowlist. Unbound code paths stay
        # ``enforce`` (the ContextVar default), so a missing binding cannot relax prose.
        # Explicit annotation: an unannotated assignment widens a ``Literal`` parameter
        # to ``str``, which then fails the ``prose_mode`` argument of the context manager.
        self._link_prose_mode: ProseMode = link_prose_mode
        self._attach_hitl_cards: AttachHitlCards | None = None

    def bind_attach_hitl_cards(self, attach: AttachHitlCards) -> None:
        """Wire HITL card minting after IntentHitlFlow is constructed."""
        self._attach_hitl_cards = attach

    @property
    def graph(self) -> CompiledStateGraph[AgentGraphState]:
        """Возвращает скомпилированный граф."""
        return self._graph

    @property
    def turn_hop_budget_ms(self) -> int:
        """Возвращает бюджет времени для перехода между узлами графа."""
        return self._turn_hop_budget_ms

    async def run_graph(
        self,
        *,
        text: str,
        thread_id: str,
        task_id: str,
        user_id: str | None = None,
        org_id: str | None = None,
        tenant_key: str | None = None,
        revision_feedback: str | None = None,
        untrusted_context: str = "",
        attachment_context: AttachmentTurnContext | None = None,
        composer_mode: ComposerMode | None = None,
        use_memory: bool = True,
        exclude_trailing_user: bool = True,
        trace_id: str | None = None,
    ) -> AgentGraphState:
        """Запускает LangGraph с dialog window + thread checkpointer config."""
        prepared = await self._prepare_graph_input(
            text=text,
            thread_id=thread_id,
            task_id=task_id,
            user_id=user_id,
            org_id=org_id,
            revision_feedback=revision_feedback,
            untrusted_context=untrusted_context,
            attachment_context=attachment_context,
            composer_mode=composer_mode,
            use_memory=use_memory,
            exclude_trailing_user=exclude_trailing_user,
            trace_id=trace_id,
        )
        recall_ctx = prepared["recall_ctx"]
        graph_input = prepared["graph_input"]
        resolved_trace_id = prepared["trace_id"]
        run_config = build_graph_run_config(thread_id=thread_id, task_id=task_id)

        with (
            bind_turn_log_context(session_id=thread_id, turn_id=task_id, trace_id=resolved_trace_id),
            # V2/D1: bound before the graph starts, so every task it creates inherits
            # the turn's URL allowlist (``asyncio.create_task`` copies the context).
            turn_link_allowlist(prepared["link_allowlist"], prose_mode=self._link_prose_mode),
            turn_recall_context(recall_ctx),
            turn_hop_timings(budget_ms=self._turn_hop_budget_ms) as hops,
            turn_token_usage() as tokens,
            turn_tool_ledger_scope(),
            # ADR 0033: the bounded loop's stop reason is recorded inside the Worker and
            # read here when the turn trace is emitted (one turn = one record).
            tool_selection_trace_scope(),
            # SPEC-007 §3 п.2: the guard's clock starts where the hop clock starts. The slot
            # is empty until the classifier binds the policy row — before that there is no
            # ceiling to enforce, and a guessed one would be worse than none.
            turn_budget_slot(started_at_monotonic=hops.started_at_monotonic),
            turn_llm_negotiation(),
            # SPEC-006 §5: one `palatium.turn` span per turn is the parent of every
            # chat/tool span — without it the per-call spans cannot be grouped.
            turn_span(
                conversation_id=thread_id,
                turn_id=task_id,
                policy_version=shipped_policy_version(),
            ),
        ):
            final_state = cast(
                "AgentGraphState",
                await self._graph.ainvoke(graph_input, config=run_config),
            )
            await self._emit_hop_observability(
                hops,
                tokens,
                thread_id=thread_id,
                task_id=task_id,
                trace_id=resolved_trace_id,
                tenant_key=tenant_key,
            )
        return final_state

    async def stream_graph(
        self,
        *,
        text: str,
        thread_id: str,
        task_id: str,
        user_id: str | None = None,
        org_id: str | None = None,
        tenant_key: str | None = None,
        revision_feedback: str | None = None,
        untrusted_context: str = "",
        attachment_context: AttachmentTurnContext | None = None,
        composer_mode: ComposerMode | None = None,
        use_memory: bool = True,
        exclude_trailing_user: bool = True,
        trace_id: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield hop progress events, then a terminal ``final_state`` event (P1.6 SSE)."""
        prepared = await self._prepare_graph_input(
            text=text,
            thread_id=thread_id,
            task_id=task_id,
            user_id=user_id,
            org_id=org_id,
            revision_feedback=revision_feedback,
            untrusted_context=untrusted_context,
            attachment_context=attachment_context,
            composer_mode=composer_mode,
            use_memory=use_memory,
            exclude_trailing_user=exclude_trailing_user,
            trace_id=trace_id,
        )
        recall_ctx = prepared["recall_ctx"]
        graph_input = prepared["graph_input"]
        resolved_trace_id = prepared["trace_id"]
        run_config = build_graph_run_config(thread_id=thread_id, task_id=task_id)

        with (
            bind_turn_log_context(session_id=thread_id, turn_id=task_id, trace_id=resolved_trace_id),
            # V2/D1: bound before the graph starts, so every task it creates inherits
            # the turn's URL allowlist (``asyncio.create_task`` copies the context).
            turn_link_allowlist(prepared["link_allowlist"], prose_mode=self._link_prose_mode),
            turn_recall_context(recall_ctx),
            turn_hop_timings(budget_ms=self._turn_hop_budget_ms) as hops,
            turn_token_usage() as tokens,
            turn_tool_ledger_scope(),
            # ADR 0033: the bounded loop's stop reason is recorded inside the Worker and
            # read here when the turn trace is emitted (one turn = one record).
            tool_selection_trace_scope(),
            # SPEC-007 §3 п.2: same clock origin as the hop collector, streaming path included
            # — otherwise a streamed turn would be guarded by a different wall than the one
            # the SLO measures (and «стрим не обрывается молча» covers this path too).
            turn_budget_slot(started_at_monotonic=hops.started_at_monotonic),
            turn_llm_negotiation(),
            # SPEC-006 §5: one `palatium.turn` span per turn is the parent of every
            # chat/tool span — without it the per-call spans cannot be grouped.
            turn_span(
                conversation_id=thread_id,
                turn_id=task_id,
                policy_version=shipped_policy_version(),
            ),
        ):
            # Dual stream: hops for SSE progress; values for terminal state without a
            # second aget_state round-trip (checkpoint_ns-as-subgraph pitfall — run_config).
            # When TurnSseBridge is bound (process_stream), multiplex answer_delta /
            # block_delta events from mid-node emits. Producer task cancels on disconnect.
            final_state: AgentGraphState | None = None
            async for event in self._cancellable_graph_events(
                graph_input=graph_input,
                run_config=run_config,
                task_id=task_id,
                thread_id=thread_id,
            ):
                if event.get("event") == "_values":
                    final_state = cast("AgentGraphState", event["state"])
                    continue
                yield event

            if final_state is None:
                snapshot = await self._graph.aget_state(run_config)
                final_state = cast("AgentGraphState", dict(snapshot.values))

            await self._emit_hop_observability(
                hops,
                tokens,
                thread_id=thread_id,
                task_id=task_id,
                trace_id=resolved_trace_id,
                tenant_key=tenant_key,
            )
            yield {
                "event": "final_state",
                "state": final_state,
                "task_id": task_id,
                "thread_id": thread_id,
            }

    async def _cancellable_graph_events(
        self,
        *,
        graph_input: AgentGraphState,
        run_config: Any,
        task_id: str,
        thread_id: str,
    ) -> AsyncIterator[dict[str, Any]]:
        """Run astream in a task so client disconnect cancels in-flight LLM work."""
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

        async def _produce() -> None:
            try:
                async for event in self._iter_graph_stream_events(
                    graph_input=graph_input,
                    run_config=run_config,
                    task_id=task_id,
                    thread_id=thread_id,
                ):
                    await queue.put(event)
            finally:
                # Sentinel unblocks the consumer even when the producer fails or is cancelled;
                # the real error (if any) is re-raised by ``await producer`` below.
                await queue.put(None)

        producer = asyncio.create_task(_produce())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield item
            await producer
        except GeneratorExit:
            producer.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await producer
            raise
        finally:
            if not producer.done():
                producer.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await producer

    async def _iter_graph_stream_events(
        self,
        *,
        graph_input: AgentGraphState,
        run_config: Any,
        task_id: str,
        thread_id: str,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield hop / answer_delta / block_delta; ``_values`` carries rolling state."""
        bridge = get_turn_sse_bridge()
        if bridge is None:
            async for item in self._graph.astream(
                graph_input,
                config=run_config,
                stream_mode=["tasks", "values"],
            ):
                async for event in self._events_from_astream_item(
                    item,
                    task_id=task_id,
                    thread_id=thread_id,
                ):
                    yield event
            return

        async for event in self._multiplex_astream_with_sse(
            bridge,
            graph_input=graph_input,
            run_config=run_config,
            task_id=task_id,
            thread_id=thread_id,
        ):
            yield event

    async def _multiplex_astream_with_sse(
        self,
        bridge: TurnSseBridge,
        *,
        graph_input: AgentGraphState,
        run_config: Any,
        task_id: str,
        thread_id: str,
    ) -> AsyncIterator[dict[str, Any]]:
        """Interleave LangGraph astream chunks with mid-node SSE deltas."""
        aiter = self._graph.astream(
            graph_input,
            config=run_config,
            stream_mode=["tasks", "values"],
        ).__aiter__()

        # typeshed types ``__anext__`` / ``Queue.get`` as Awaitable, but create_task
        # requires a Coroutine — wrap so the call site stays typed without cast.
        async def _next_graph_item() -> object:
            return await aiter.__anext__()

        async def _next_sse_event() -> dict[str, Any]:
            return await bridge.queue.get()

        graph_task: asyncio.Task[object] | None = asyncio.create_task(_next_graph_item())
        sse_task: asyncio.Task[dict[str, Any]] | None = asyncio.create_task(_next_sse_event())
        try:
            while graph_task is not None:
                wait_set = {t for t in (graph_task, sse_task) if t is not None}
                done, _pending = await asyncio.wait(wait_set, return_when=asyncio.FIRST_COMPLETED)
                if sse_task is not None and sse_task in done:
                    yield _with_turn_ids(sse_task.result(), task_id=task_id, thread_id=thread_id)
                    sse_task = asyncio.create_task(_next_sse_event())
                if graph_task is not None and graph_task in done:
                    try:
                        item = graph_task.result()
                    except StopAsyncIteration:
                        graph_task = None
                        break
                    async for event in self._events_from_astream_item(
                        item,
                        task_id=task_id,
                        thread_id=thread_id,
                    ):
                        yield event
                    graph_task = asyncio.create_task(_next_graph_item())
            async for event in _drain_sse_bridge(bridge, task_id=task_id, thread_id=thread_id):
                yield event
        finally:
            _cancel_pending_tasks(graph_task, sse_task)

    @staticmethod
    async def _events_from_astream_item(
        item: object,
        *,
        task_id: str,
        thread_id: str,
    ) -> AsyncIterator[dict[str, Any]]:
        if not isinstance(item, tuple) or len(item) != 2:
            return
        mode, chunk = item
        if mode == "tasks" and isinstance(chunk, dict):
            # `tasks` шлёт два события на узел: старт (payload без `result`) и
            # финиш. Индикатору нужен СТАРТ: фаза должна называть шаг, который
            # выполняется сейчас. Финиш повторил бы имя и откатил фазу назад.
            if "result" in chunk:
                return
            node_name = chunk.get("name")
            if node_name:
                yield {
                    "event": "hop",
                    "node": str(node_name),
                    "task_id": task_id,
                    "thread_id": thread_id,
                }
        elif mode == "values" and isinstance(chunk, dict):
            yield {
                "event": "_values",
                "state": dict(chunk),
                "task_id": task_id,
                "thread_id": thread_id,
            }

    @staticmethod
    def _resolve_turn_trace_id(trace_id: str | None) -> str:
        """One trace per turn: mint it, never inherit the ambient request trace (C1, I14).

        ``trace_id_var`` is bound once per HTTP/SSE request. Reading it here made every
        later turn in the same context reuse the first turn's id (log 20.11:
        ``88c7b5e7…`` on two turn ids). A client-supplied header is still propagated;
        otherwise ``resolve_trace_id`` mints a fresh uuid4, so ``trace_id -> {turn_id}``
        stays one-to-one.
        """
        return resolve_trace_id(header_value=trace_id)

    async def _prepare_graph_input(
        self,
        *,
        text: str,
        thread_id: str,
        task_id: str,
        user_id: str | None,
        org_id: str | None,
        revision_feedback: str | None,
        untrusted_context: str,
        attachment_context: AttachmentTurnContext | None,
        composer_mode: ComposerMode | None = None,
        use_memory: bool = True,
        exclude_trailing_user: bool = True,
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        """Pre-graph I/O of one turn, already inside the turn's log identity (C8b, I14).

        Everything here (the attachment resolver, the profile-slot capture, recall, the
        session reads) runs *before* ``graph.ainvoke`` and used to log without ``turn_id``:
        the audit could not say why a turn resolved or refused a file (harness audit T15,
        ``untied=18/25``). The turn owns this I/O, so it binds its own correlation scope
        instead of relying on the graph invocation that has not started yet.
        """
        with bind_log_context(session_id=thread_id, turn_id=task_id):
            return await self._prepare_graph_input_inner(
                text=text,
                thread_id=thread_id,
                task_id=task_id,
                user_id=user_id,
                org_id=org_id,
                revision_feedback=revision_feedback,
                untrusted_context=untrusted_context,
                attachment_context=attachment_context,
                composer_mode=composer_mode,
                use_memory=use_memory,
                exclude_trailing_user=exclude_trailing_user,
                trace_id=trace_id,
            )

    async def _prepare_graph_input_inner(
        self,
        *,
        text: str,
        thread_id: str,
        task_id: str,
        user_id: str | None,
        org_id: str | None,
        revision_feedback: str | None,
        untrusted_context: str,
        attachment_context: AttachmentTurnContext | None,
        composer_mode: ComposerMode | None = None,
        use_memory: bool = True,
        exclude_trailing_user: bool = True,
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        """Parallel pre-graph I/O + scratchpad-only recall (durable deferred to continuation)."""
        resolved_trace_id = self._resolve_turn_trace_id(trace_id)

        dialog_window, pad, session, image_parts, thread_resolution = await asyncio.gather(
            self.load_dialog_window(thread_id=thread_id),
            self._load_scratchpad(thread_id=thread_id, user_id=user_id),
            self._session_service.get_session(thread_id=thread_id),
            # Admission overlaps the dialog/session I/O instead of adding a hop: the
            # decision is one per turn, and workers then read it from state (ADR 0007).
            self._admitted_image_parts(attachment_context),
            # The registry read is independent of the dialog/session loads, so it rides
            # the same hop; the outcome is stored in ``turn_state`` and the channel below.
            self.resolve_thread_reference(text=text, thread_id=thread_id, user_id=user_id, turn_id=task_id),
        )
        document_parts = self._admitted_document_parts(attachment_context)
        # Read once here, from the session row already loaded above: nodes then read the
        # channel instead of re-asking the store (SPEC-002 §5).
        turn_state = project_turn_state(
            session,
            thread_id=thread_id,
            policy_version=shipped_policy_version(),
        )
        turn_state = self._maybe_clear_pending_file_choice(turn_state, session=session)
        # P3: open user_goal lives in sessions.context — apply this turn's ask before graph.
        task_state = TaskStatePolicy.apply_user_turn(
            project_task_state(session, thread_id=thread_id),
            thread_id=thread_id,
            user_text=text,
        )

        if exclude_trailing_user and dialog_window.turns and dialog_window.turns[-1].role == "user":
            prior_turns = dialog_window.turns[:-1]
        else:
            prior_turns = dialog_window.turns
        prior_window = DialogTurnWindow(
            thread_id=thread_id,
            turns=prior_turns,
            limit=dialog_window.limit,
        )

        prior_locale: str | None = None
        ui_locale: str | None = None
        if session is not None and isinstance(session.context, dict):
            prior_raw = session.context.get("response_locale")
            ui_raw = session.context.get("ui_locale")
            prior_locale = prior_raw if isinstance(prior_raw, str) else None
            ui_locale = ui_raw if isinstance(ui_raw, str) else None
        response_locale = ReplyLocalePolicy.resolve(
            user_text=text,
            prior_locale=prior_locale,
            ui_locale=ui_locale,
        )

        slot_answer, name_hypothesis, address_clarify = await self._resolve_pre_graph_profile_captures(
            window=prior_window,
            text=text,
            user_id=user_id,
            thread_id=thread_id,
            use_memory=use_memory,
            response_locale=response_locale,
        )

        # P1.5: scratchpad pins only pre-graph; durable search deferred via MemoryRecallPolicy.
        memory_recall = await recall_for_thread(
            None,
            thread_id=thread_id,
            query=text,
            user_id=user_id,
            org_id=org_id,
            limit=self._recall_max_items,
            max_chars=self._recall_max_chars,
            min_confidence=self._recall_min_confidence,
            scratchpad=pad,
        )
        prompt_budget = MemoryPromptBudget(
            dialog_max_chars=self._contextualizer_dialog_max_chars,
            memory_max_items=self._recall_max_items,
            memory_max_chars=self._recall_max_chars,
            worker_summary_max_chars=self._worker_summary_max_chars,
            mcp_tool_output_max_chars=self._mcp_tool_output_max_chars,
        )
        # Defense in depth: when personalization is off, durable ports stay None so
        # a policy miss cannot still search Medium/L4 (W11).
        durable_port = self._memory_port if use_memory else None
        durable_graph = self._graph_write if use_memory else None
        recall_ctx = TurnRecallContext(
            memory_port=durable_port,
            thread_id=thread_id,
            query=text,
            user_id=user_id,
            org_id=org_id,
            limit=self._recall_max_items,
            max_chars=self._recall_max_chars,
            min_confidence=self._recall_min_confidence,
            scratchpad=pad,
            graph_write=durable_graph,
            as_of=datetime.now(UTC),
            origin_ceiling=self._origin_ceiling,
        )
        # The ask names a thread file (unique name, a named subset, or a named miss): derived
        # from the single resolution above, never from a second registry read.
        thread_file_named = thread_resolution is not None and FileReferencePolicy.promotes_thread_file_reread(
            thread_resolution,
        )
        if thread_file_named:
            logger.info(
                "attachment.thread_file_named",
                thread_id=thread_id,
                turn_id=task_id,
                reason=thread_resolution.reason if thread_resolution is not None else "",
                status=thread_resolution.status if thread_resolution is not None else "",
            )
        # C4: the register is turn state, not a per-answer choice. Evidence is this turn's
        # user words; no evidence keeps the stored register, so a thread cannot flip forms.
        resolved_turn_state = TurnStateService.apply_address_formality(
            TurnStateService.apply_resolution(
                turn_state,
                resolution_to_documents(
                    thread_resolution,
                    explicit_ids=attachment_context.attachment_ids if attachment_context is not None else (),
                    previous=turn_state,
                ),
            ),
            text,
        )
        if resolved_turn_state.address_formality != turn_state.address_formality:
            logger.info(
                "turn_state.address_formality",
                thread_id=thread_id,
                address_formality=resolved_turn_state.address_formality,
            )
        graph_input: AgentGraphState = {
            "task_id": task_id,
            "trace_id": resolved_trace_id,
            "user_text": text,
            "thread_id": thread_id,
            "user_id": (user_id or "").strip(),
            "org_id": (org_id or "").strip(),
            "dialog_window": prior_window,
            # «В треде уже был ответ ассистента» — the one definition of an open thread
            # (same window the writer sees). A phatic turn may greet only when this is
            # ``opening``; the scenario check reads it back from the checkpoint instead of
            # matching the answer against a greeting word list.
            "phatic_opening": "prior" if prior_window.assistant_contents() else "opening",
            "memory_recall": memory_recall,
            "prompt_budget": prompt_budget,
            # Состояние хода прочитано здесь один раз, из уже загруженной строки сессии
            # (SPEC-002 §5): узлы не переспрашивают хранилище и не угадывают активный файл.
            # Резолвер вызван ровно один раз (gather выше); его исход отображён в документы
            # хода той же функцией, которой пользуется запись в конце хода.
            "turn_state": resolved_turn_state,
            "task_state": task_state,
            "goal_topic_retries": 0,
            "file_reference_resolution": thread_resolution,
            "revisions_count": 0,
            "response_locale": response_locale,
            "untrusted_context": untrusted_context,
            "attachment_context": attachment_context or AttachmentTurnContext(),
            "image_parts": image_parts,
            "document_parts": document_parts,
            "thread_file_named": thread_file_named,
            "has_thread_files": await self._thread_has_files(
                dialog=prior_window,
                thread_id=thread_id,
                user_id=user_id,
            ),
            "use_memory": use_memory,
        }
        if slot_answer is not None:
            # The Formatter confirms the stored fact for this turn (``_profile_slot_answer_result``).
            # ``reason`` selects ack wording (address preference → «Хорошо, {name}», not identity claim).
            graph_input["profile_slot_answer"] = {
                "slot": slot_answer.slot,
                "value": slot_answer.value,
                "reason": slot_answer.reason,
            }
        elif name_hypothesis is not None:
            graph_input["profile_name_hypothesis"] = {
                "slot": name_hypothesis.slot,
                "value": name_hypothesis.value,
            }
        elif address_clarify:
            # One closed ask with firstName/lastName options (P2a) — not an open name question.
            graph_input["requires_clarification"] = True
            graph_input["clarification_question"] = address_clarify
        if composer_mode is not None:
            graph_input["composer_mode"] = composer_mode
        if revision_feedback and revision_feedback.strip():
            graph_input["revision_feedback"] = revision_feedback.strip()[:4_000]
        return {
            "graph_input": graph_input,
            "recall_ctx": recall_ctx,
            "trace_id": resolved_trace_id,
            # V2/D1: sources are the turn's own inputs only. ``worker_summary`` is not
            # one of them: the worker mirrors the document, so its prose would vouch for
            # a URL it just copied out of an injection.
            "link_allowlist": LinkAllowlist.from_sources(
                text,
                untrusted_context,
                prior_window.latest_assistant_content(),
            ),
        }

    async def _resolve_pre_graph_profile_captures(
        self,
        *,
        window: DialogTurnWindow,
        text: str,
        user_id: str | None,
        thread_id: str,
        use_memory: bool,
        response_locale: str | None = None,
    ) -> tuple[SlotAnswer | None, SlotAnswer | None, str | None]:
        """Denial / address pref / slot answer / stated fact / bare-name before the graph.

        Returns ``(verified_or_confirm_slot, bare_name_hypothesis, address_clarify)``.
        At most one owns the turn: a verified capture, a bare-name hypothesis, or a
        one-shot disambiguation question with profile options (P2a).
        """
        # Wrong asserted name («Тебя зовут Где.» → «нет»): erase before any capture so this
        # turn's identity read does not restated the rejected value.
        await self._clear_denied_preferred_name(
            window=window,
            text=text,
            user_id=user_id,
            thread_id=thread_id,
            use_memory=use_memory,
        )
        # P2a: «обращайся по имени» / possessive «мое» after our name ask — before the
        # social classifier treats the turn as a new topic.
        address_slot, address_clarify = await self._capture_address_preference(
            window=window,
            text=text,
            user_id=user_id,
            thread_id=thread_id,
            use_memory=use_memory,
            response_locale=response_locale,
        )
        if address_slot is not None or address_clarify:
            return address_slot, None, address_clarify
        # Owner hypothesis X1: «гена» after our own «Как к тебе обращаться?» is the slot
        # value, not a new intent. Resolved and stored before the graph runs, so this very
        # turn can confirm the fact instead of greeting or asking again.
        slot_answer = await self._capture_profile_slot_answer(
            window=window,
            text=text,
            user_id=user_id,
            thread_id=thread_id,
            use_memory=use_memory,
        )
        # «да» after «Тебя зовут X?» promotes the staged inferred name to verified.
        if slot_answer is None:
            slot_answer = await self._confirm_name_hypothesis(
                window=window,
                text=text,
                user_id=user_id,
                thread_id=thread_id,
                use_memory=use_memory,
            )
        # D4 / alive A: explicit statement («меня зовут …», «я живу в …») writes the
        # canonical profile key pre-graph. When the short-answer path did not already
        # claim the turn, the stated fact becomes ``profile_slot_answer`` so the graph
        # confirms the slot (identity card) and never stages mem-save HITL for it.
        stated = await self._capture_stated_profile_fact(
            text=text,
            user_id=user_id,
            thread_id=thread_id,
            use_memory=use_memory,
        )
        # Confirm card owns name/location only (identity FTL). Locale/org still write
        # silently — no mem-save HITL, but no identity_reply confirm either.
        if (
            slot_answer is None
            and stated is not None
            and stated.slot
            in {
                "user.preferred_name",
                "user.location",
            }
        ):
            slot_answer = stated
        name_hypothesis: SlotAnswer | None = None
        # Bare token («геннадий») without a slot ask / statement → inferred staging +
        # «Тебя зовут X?» this turn; verified write only after confirm (alive).
        if slot_answer is None and stated is None:
            name_hypothesis = await self._stage_bare_name_hypothesis(
                window=window,
                text=text,
                user_id=user_id,
                thread_id=thread_id,
                use_memory=use_memory,
            )
        return slot_answer, name_hypothesis, None

    async def _capture_address_preference(
        self,
        *,
        window: DialogTurnWindow,
        text: str,
        user_id: str | None,
        thread_id: str,
        use_memory: bool,
        response_locale: str | None,
    ) -> tuple[SlotAnswer | None, str | None]:
        """Apply «по имени» / resolve possessive slot replies using SED name parts (P2a)."""
        if not use_memory or self._memory_port is None:
            return None, None
        owner = (user_id or "").strip()
        if not owner:
            return None, None
        from palatium_ai.application.services.memory_recall import load_profile

        profile = await load_profile(self._memory_port, user_id=owner)
        first = profile.first_name if profile is not None else None
        last = profile.last_name if profile is not None else None
        lang = (response_locale or "ru").split("-")[0].lower()

        decision = AddressPreferencePolicy.resolve(text, first_name=first, last_name=last)
        if decision is None:
            decision = AddressPreferencePolicy.resolve_slot_reply(
                prior_assistant_text=window.latest_assistant_content(),
                user_text=text,
                first_name=first,
                last_name=last,
            )
        if decision is None:
            return None, None
        if decision.kind == "disambiguate":
            options = decision.ask_options or ()
            question = AddressPreferencePolicy.disambiguation_question(options, lang=lang)
            if not question:
                return None, None
            logger.info("address_preference.disambiguate", thread_id=thread_id)
            return None, question
        preferred = (decision.preferred_name or "").strip()
        if not preferred:
            return None, None
        stored = await MemoryWriteService(self._memory_port).put_profile_slot(
            user_id=owner,
            thread_id=thread_id,
            slot="user.preferred_name",
            value=preferred,
            source="address_preference",
            trust="verified",
        )
        # Idempotent apply (P2a seed already = firstName): still confirm «Хорошо, {name}»
        # even when put is a no-op / rejected as unchanged (P3b).
        if not stored:
            logger.info(
                "address_preference.already_set",
                thread_id=thread_id,
                reason=decision.reason,
            )
        else:
            logger.info("address_preference.applied", thread_id=thread_id, reason=decision.reason)
        return SlotAnswer(slot="user.preferred_name", value=preferred, reason=decision.reason), None

    async def _clear_denied_preferred_name(
        self,
        *,
        window: DialogTurnWindow,
        text: str,
        user_id: str | None,
        thread_id: str,
        use_memory: bool,
    ) -> bool:
        """Erase preferred_name when the user denies the assistant's asserted name."""
        if not use_memory or self._memory_port is None:
            return False
        owner = (user_id or "").strip()
        if not owner:
            return False
        if not SlotAnswerPolicy.denies_stated_name(
            prior_assistant_text=window.latest_assistant_content(),
            user_text=text,
        ):
            return False
        cleared = await MemoryWriteService(self._memory_port).clear_profile_slot(
            user_id=owner,
            slot="user.preferred_name",
            thread_id=thread_id,
        )
        if cleared:
            logger.info("profile_slot.denied_cleared", slot="user.preferred_name", thread_id=thread_id)
        return cleared

    async def _capture_profile_slot_answer(
        self,
        *,
        window: DialogTurnWindow,
        text: str,
        user_id: str | None,
        thread_id: str,
        use_memory: bool,
    ) -> SlotAnswer | None:
        """Store the value of the slot question the previous answer asked (owner X1).

        Deterministic, pre-graph, no model: the previous answer is read from the dialog window
        (not from a contextualizer excerpt), ``SlotAnswerPolicy`` recognises our own question
        plus a short nominal reply, and the write goes through the one gated system path.
        ``use_memory=False`` (W11) means "hide, do not write": no capture at all.
        """
        if not use_memory or self._memory_port is None:
            return None
        owner = (user_id or "").strip()
        if not owner:
            return None
        prior_assistant = window.latest_assistant_content()
        answer = SlotAnswerPolicy.resolve(
            prior_assistant_text=prior_assistant,
            user_text=text,
        )
        if answer is None:
            return None
        # Org slot: reject SlotAnswer over-accept of imperatives («создай новый документ»).
        if answer.slot == "user.org":
            from palatium_ai.domain.policies.identity_org_session import IdentityOrgSessionPolicy

            if not IdentityOrgSessionPolicy.answered_open_org_slot(
                prior_assistant_text=prior_assistant,
                user_text=text,
            ):
                return None
        stored = await MemoryWriteService(self._memory_port).put_profile_slot(
            user_id=owner,
            thread_id=thread_id,
            slot=answer.slot,
            value=answer.value,
        )
        if not stored:
            # Scan/PII gate refused the value: the turn must not claim a fact it did not store.
            logger.warning("profile_slot.capture_rejected", slot=answer.slot, thread_id=thread_id)
            return None
        logger.info("profile_slot.captured", slot=answer.slot, thread_id=thread_id)
        return answer

    async def _confirm_name_hypothesis(
        self,
        *,
        window: DialogTurnWindow,
        text: str,
        user_id: str | None,
        thread_id: str,
        use_memory: bool,
    ) -> SlotAnswer | None:
        """Promote staged inferred name after «Тебя зовут X?» + affirmative ack."""
        if not use_memory or self._memory_port is None:
            return None
        owner = (user_id or "").strip()
        if not owner:
            return None
        prior = window.latest_assistant_content()
        if not SlotAnswerPolicy.prior_is_name_hypothesis(prior):
            return None
        if not SlotAnswerPolicy.is_name_confirm_ack(text):
            return None
        from palatium_ai.application.services.memory_recall import load_profile

        profile = await load_profile(self._memory_port, user_id=owner)
        pending = profile.unverified_name if profile is not None else None
        if not pending:
            return None
        stored = await MemoryWriteService(self._memory_port).put_profile_slot(
            user_id=owner,
            thread_id=thread_id,
            slot="user.preferred_name",
            value=pending,
            source="profile_name_confirm",
            trust="verified",
        )
        if not stored:
            logger.warning("profile_name_confirm.rejected", thread_id=thread_id)
            return None
        logger.info("profile_name_confirm.verified", thread_id=thread_id)
        return SlotAnswer(slot="user.preferred_name", value=pending, reason="name_hypothesis_ack")

    async def _stage_bare_name_hypothesis(
        self,
        *,
        window: DialogTurnWindow,
        text: str,
        user_id: str | None,
        thread_id: str,
        use_memory: bool,
    ) -> SlotAnswer | None:
        """Stage a bare name as inferred and ask «Тебя зовут X?» (no verified write yet)."""
        if not use_memory or self._memory_port is None:
            return None
        owner = (user_id or "").strip()
        if not owner:
            return None
        # Already answering / denying a prior name turn — not a fresh bare offer.
        prior = window.latest_assistant_content()
        if SlotAnswerPolicy.prior_is_name_hypothesis(prior):
            return None
        if SlotAnswerPolicy.resolve(prior_assistant_text=prior, user_text=text) is not None:
            return None
        candidate = SlotAnswerPolicy.bare_name_candidate(text, prior_assistant_text=prior)
        if candidate is None:
            return None
        from palatium_ai.application.services.memory_recall import load_profile

        profile = await load_profile(self._memory_port, user_id=owner)
        if profile is not None and profile.usable_name:
            # Verified name already held — bare token is not a fresh hypothesis.
            return None
        stored = await MemoryWriteService(self._memory_port).put_profile_slot(
            user_id=owner,
            thread_id=thread_id,
            slot="user.preferred_name",
            value=candidate,
            source="bare_name_hypothesis",
            trust="inferred",
        )
        if not stored:
            logger.warning("bare_name_hypothesis.rejected", thread_id=thread_id)
            return None
        logger.info("bare_name_hypothesis.staged", thread_id=thread_id)
        return SlotAnswer(slot="user.preferred_name", value=candidate, reason="bare_name_hypothesis")

    async def _capture_stated_profile_fact(
        self,
        *,
        text: str,
        user_id: str | None,
        thread_id: str,
        use_memory: bool,
    ) -> SlotAnswer | None:
        """Store a fact the user stated outright, under the profile's canonical key (D4).

        «меня зовут Геннадий» is the one fact a later turn cannot rebuild from the dialog:
        by the time it is asked for, the sentence scrolled out of the window. Leaving it to
        sleep-time extract meant the value landed under the extractor's own ``key_hint``, so
        the profile read (which asks for ``profile:<slot>``) never saw it.

        Deterministic and pre-graph: the predicate is the same one that annotates admission,
        the write is the same gated system path as the slot answer, and ``use_memory=False``
        (W11) means "do not keep it" — no write at all. Returns the ``SlotAnswer`` when the
        write landed so the turn can confirm via ``profile_slot_answer`` (alive A). The log
        carries the slot only; the value is user content and stays out of logs (020).
        """
        if not use_memory or self._memory_port is None:
            return None
        owner = (user_id or "").strip()
        if not owner:
            return None
        statement = ExtractAdmissionPolicy.stated_profile_fact(text)
        if statement is None:
            return None
        stored = await MemoryWriteService(self._memory_port).put_profile_slot(
            user_id=owner,
            thread_id=thread_id,
            slot=statement.slot,
            value=statement.value,
            source="profile_statement_capture",
        )
        if not stored:
            # Scan/PII gate refused the value: nothing was written, so nothing is claimed.
            logger.warning("profile_statement.rejected", slot=statement.slot, thread_id=thread_id)
            return None
        logger.info("profile_statement.captured", slot=statement.slot, thread_id=thread_id)
        return statement

    def _suppress_repeat(
        self,
        result: FormatterTaskResult,
        *,
        final_state: AgentGraphState,
        text: str,
        thread_id: str,
        task_id: str,
        task_kind: str,
    ) -> FormatterTaskResult:
        """Replace an answer the thread has already given to this ask with an admission (X3/S2).

        The deterministic paths are stateless, so without this fuse a turn that failed to
        advance re-renders the same sentence for as long as the user repeats the input. The
        rule is the *pair*: this exact answer already closed this exact ask somewhere in the
        window. Comparing only the previous answer made the fuse forget its own verdict — the
        admission is a different text, so the next card looked new and the tread oscillated
        «card → admission → card». The pair count survives that insertion, and a turn that
        actually advances produces a different text or answers a different ask, so it leaves
        the blocked set by itself. A blocked answer is not edited into something plausible —
        it becomes the machine reason ``repeat_suppressed`` with ``status=failure``.

        One exception, from the policy table rather than from taste: a row in
        ``IDEMPOTENT_ANSWER_KINDS`` reads stored state, so the same answer to the same ask is
        the truth (a profile fact asked twice), not a fault — the verdict is
        ``idempotent_state_answer`` and the answer leaves unchanged. The measurement is still
        logged, so the repeat is visible without being blamed. Social is never exempt
        (``renders_deterministic_social`` is always false after ADR 0020 alive): every
        social answer is composed voice and stays under the fuse.
        """
        from palatium_ai.application.orchestration import writer as answer_writer
        from palatium_ai.application.orchestration.policy import IDEMPOTENT_ANSWER_KINDS

        prior_turns = _dialog_pairs(final_state)
        verdict = RepeatGuard.evaluate(
            answer_text=assistant_turn_content(result),
            user_text=text,
            prior_turns=prior_turns,
            idempotent_state_answer=(
                task_kind in IDEMPOTENT_ANSWER_KINDS or answer_writer.renders_deterministic_social(final_state)
            ),
            composed_answer=_answer_is_composed(final_state, result),
        )
        logger.info(
            "answer.repeat_check",
            task_id=task_id,
            thread_id=thread_id,
            task_kind=task_kind,
            blocked=verdict.blocked,
            reason=verdict.reason,
            **verdict.fingerprint.as_log_fields(),
        )
        if not verdict.blocked:
            return result
        locale = str(final_state.get("response_locale") or "")
        if not locale and result.output is not None:
            locale = result.output.locale
        document = _repeat_answer_document(final_state, locale=locale)
        if document is None:
            return result
        return result.model_copy(
            update={
                "output": document,
                "status": "failure",
                "confidence": 0.0,
                "error": "repeat_suppressed",
                "requires_review": False,
            }
        )

    @staticmethod
    def _maybe_clear_pending_file_choice(turn_state: TurnState, *, session: object | None) -> TurnState:
        """B2 default clears pending after one turn; reoffer/hold keep it (sprint A / alive)."""
        if turn_state.pending_file_choice is None:
            return turn_state
        from palatium_ai.domain.hitl.file_choice import HITL_FILE_CHOICE_HOLD_KEY, HITL_FILE_CHOICE_REOFFER_KEY

        context = getattr(session, "context", None)
        if isinstance(context, dict):
            reoffer = str(context.get(HITL_FILE_CHOICE_REOFFER_KEY) or "").strip() == "1"
            hold = str(context.get(HITL_FILE_CHOICE_HOLD_KEY) or "").strip() == "1"
            if reoffer or hold:
                return turn_state
        return turn_state.model_copy(update={"pending_file_choice": None})

    @staticmethod
    def _record_pending_file_choice(final_state: AgentGraphState, formatted: FormatterTaskResult) -> None:
        """Store the open file-choice question the card *actually* asked (B2).

        Read back from the minted card, not from the resolution that produced it: the
        next turn's «второй» must mean the second button the user can see, and a card
        that never reached the screen must not leave a question behind. No file card on
        this turn closes any earlier one (the question lives exactly one turn).
        """
        state = final_state.get("turn_state")
        if not isinstance(state, TurnState):
            return
        pending = None
        for card in formatted.hitl_cards:
            pending = FileChoiceCardPolicy.pending_from_actions(card.options)
            if pending is not None:
                break
        if pending != state.pending_file_choice:
            final_state["turn_state"] = state.model_copy(update={"pending_file_choice": pending})

    async def _export_answer_on_request(
        self,
        formatted: FormatterTaskResult,
        *,
        text: str,
        thread_id: str,
        task_id: str,
        user_id: str | None,
    ) -> None:
        """ADR-0043 A2: назвал носитель — получил файл в треде.

        Только успешный финальный ответ: неоднозначность, отказ и «на проверку» файла
        не порождают. Ошибка экспорта не имеет права съесть ответ, поэтому это
        граница побочного эффекта: пишем warn и продолжаем ход.
        """
        exporter = self._answer_exporter
        if exporter is None or user_id is None:
            return
        if formatted.status != "success" or formatted.requires_review or formatted.output is None:
            return
        try:
            await exporter.export_requested(
                user_text=text,
                document=formatted.output,
                thread_id=thread_id,
                task_id=task_id,
                user_id=user_id,
            )
        except (AttachmentError, ExportFormatUnavailableError, OSError, RuntimeError, ValueError) as exc:
            logger.warning(
                "answer_export.failed",
                thread_id=thread_id,
                turn_id=task_id,
                exc_type=type(exc).__name__,
                reason=str(exc)[:200],
            )

    def _emit_turn_trace(
        self,
        final_state: AgentGraphState,
        formatted: FormatterTaskResult,
        *,
        text: str,
        thread_id: str,
        task_id: str,
    ) -> None:
        """ADR 0033: compact turn trace (tools/hops/stop/tokens) — no secrets, fail-soft."""
        try:
            refusal = str(final_state.get("refusal_reason") or "").strip() or None
            needs_user = bool(formatted.hitl_cards) or bool(final_state.get("requires_clarification"))
            stop = resolve_stop_reason(
                budget_exhausted=bool(final_state.get("budget_exhausted")),
                refusal_reason=refusal,
                needs_user=needs_user,
            )
            topic = resolve_topic_verdict(
                goal_topic_retries=int(final_state.get("goal_topic_retries") or 0),
                answer_path=str(final_state.get("answer_path") or "") or None,
            )
            payload = build_turn_trace(
                stop_reason=stop,
                refusal_ftl_key=refusal,
                topic_verdict=topic,
                user_text=text,
                # ADR 0033: which bounded-loop arm ran and why it stopped. Empty when the
                # loop never ran — the pipeline turn keeps its trace shape.
                extra=tool_selection_trace_fields(),
            )
            emit_turn_trace(payload, thread_id=thread_id, turn_id=task_id)
        except Exception:  # noqa: BLE001 — observability never fails the turn
            logger.debug("agent.turn.trace.emit_skipped")

    def _log_answer_fingerprint(
        self,
        result: FormatterTaskResult,
        *,
        final_state: AgentGraphState,
        text: str,
        thread_id: str,
        task_id: str,
    ) -> None:
        """The ``answer.writer`` line that makes a repeat detectable (owner Task 2).

        The decision line (``stage="decision"``) was written before a single character of the
        answer existed, so it could not say *which* answer it produced. This line carries the
        digest and the series length; without it "the same answer twice" is unobservable, and
        user text stays out of logs (I4: a digest, not the sentence).
        """
        prior_turns = _dialog_pairs(final_state)
        fingerprint = fingerprint_answer(
            text=assistant_turn_content(result),
            prior_turns=prior_turns,
            current_user_text=text,
        )
        logger.info(
            "answer.writer",
            stage="final",
            writer=str(final_state.get("presentation_owner") or "formatter"),
            reason=str(final_state.get("presentation_owner_reason") or ""),
            task_id=task_id,
            thread_id=thread_id,
            **fingerprint.as_log_fields(),
        )

    async def _load_scratchpad(self, *, thread_id: str, user_id: str | None = None) -> SessionScratchpad | None:
        if self._scratchpad is None:
            return None
        return await self._scratchpad.load(thread_id=thread_id, user_id=user_id)

    async def _admitted_image_parts(self, attachment_context: AttachmentTurnContext | None) -> tuple[ImagePart, ...]:
        """Images this turn may send to the vision gateway (ADR 0007), decided once.

        Without a wired service the vision route is off (fail-closed). A store failure
        degrades to "no images" with a warning instead of failing the turn: the fenced
        text is still a valid answer path, and silently dropping the picture is exactly
        what the denial vocabulary exists to make visible (040).
        """
        if self._vision_images is None or attachment_context is None or not attachment_context.blocks:
            return ()
        try:
            outcome = await self._vision_images.parts_for_blocks(attachment_context.blocks)
        except Exception as exc:  # noqa: BLE001  # degradation: store hiccup must not kill a text turn (035)
            logger.warning(
                "vision.turn_images_unavailable",
                error=str(exc),
                block_count=len(attachment_context.blocks),
            )
            return ()
        return outcome.parts

    def _admitted_document_parts(self, attachment_context: AttachmentTurnContext | None) -> tuple[DocumentPart, ...]:
        """Text attachments as citeable provider document blocks (W3a), decided once."""
        from palatium_ai.domain.policies.document_parts import document_parts_from_blocks

        if attachment_context is None or not attachment_context.blocks:
            return ()
        return document_parts_from_blocks(attachment_context.blocks)

    async def resolve_thread_reference(
        self,
        *,
        text: str,
        thread_id: str,
        user_id: str | None,
        turn_id: str = "",
    ) -> FileReferenceResolution | None:
        """One deterministic resolution of the ask against this thread's attachment registry.

        Intent's ``file_reference`` axis is one LLM judgement over a free-form ask and
        misses paraphrases ("покажи текст файла Кодекс корпоративной этики"), which
        then routed a storage re-read into a knowledge search and ended in "nothing
        found" (055). The attachment registry is a fact, so a *named* match is applied
        before any routing: ``ambiguous`` / ``single_thread_file`` stay Intent-driven,
        otherwise an unrelated ask could drag the dialog's only document into the answer.

        ``None`` means "no resolution happened" (no registry, no owner, empty ask) or the
        registry read failed: resolution is an optimisation of a routing axis, not a gate,
        so a broken store degrades to the previous behaviour instead of failing the turn
        (030.8). One call per turn: the outcome is stored in state, never recomputed.
        """
        resolver = self._file_reference_resolver
        owner = (user_id or "").strip()
        if resolver is None or not owner or not (thread_id or "").strip() or not text.strip():
            return None
        try:
            return await resolver.resolve(
                user_id=owner,
                thread_id=thread_id,
                hint_text=text,
                turn_id=turn_id,
            )
        except Exception:
            logger.exception("thread file reference resolution failed", thread_id=thread_id)
            return None

    async def _names_thread_file(
        self,
        *,
        text: str,
        thread_id: str,
        user_id: str | None,
        turn_id: str = "",
    ) -> bool:
        """True when the ask deterministically names a file this dialog already holds.

        A thin projection of ``resolve_thread_reference`` for the mid-graph rehydrate
        callback: the identity decision itself lives in the resolver policy, and the
        caller must not grow a second opinion about what counts as a named file.
        """
        resolution = await self.resolve_thread_reference(
            text=text,
            thread_id=thread_id,
            user_id=user_id,
            turn_id=turn_id,
        )
        named = resolution is not None and FileReferencePolicy.promotes_thread_file_reread(resolution)
        if named:
            # Unique name *or* name-driven ambiguous/no_match: Continuity must set
            # file_reference before routing (W10.1 P0.3 — card / refusal path needs it).
            logger.info(
                "attachment.thread_file_named",
                thread_id=thread_id,
                turn_id=turn_id,
                reason=resolution.reason if resolution is not None else "",
                status=resolution.status if resolution is not None else "",
            )
        return named

    async def _thread_has_files(
        self,
        *,
        dialog: DialogTurnWindow,
        thread_id: str,
        user_id: str | None,
    ) -> bool:
        """Registry or dialog payloads: uploads survive after payload turns age out."""
        from palatium_ai.domain.policies.attachment_stickiness import AttachmentStickinessPolicy

        if AttachmentStickinessPolicy.thread_has_files(dialog):
            return True
        resolver = self._file_reference_resolver
        owner = (user_id or "").strip()
        if resolver is None or not owner or not (thread_id or "").strip():
            return False
        try:
            return await resolver.thread_has_readable_files(user_id=owner, thread_id=thread_id)
        except Exception:
            logger.exception("thread registry file probe failed", thread_id=thread_id)
            return False

    async def _emit_hop_observability(
        self,
        hops: object,
        tokens: object,
        *,
        thread_id: str,
        task_id: str,
        trace_id: str,
        tenant_key: str | None,
    ) -> None:
        # Use collector.budget_ms (may be strategy-scaled after weaving), not the
        # static wiring default — otherwise format_only soft-degrade never matches logs.
        hop_fields = hops.budget_status()  # type: ignore[attr-defined]
        token_fields = tokens.as_log_fields()  # type: ignore[attr-defined]
        logger.info(
            "agent.turn.hops",
            thread_id=thread_id,
            task_id=task_id,
            trace_id=trace_id,
            **hop_fields,
            **token_fields,
        )
        if hop_fields["hop_budget_exceeded"]:
            agent_metrics.record_turn_hop_budget_exceeded()
            logger.warning(
                "agent.turn.slow",
                thread_id=thread_id,
                task_id=task_id,
                trace_id=trace_id,
                hop_slowest_node=hop_fields["hop_slowest_node"],
                hop_slowest_ms=hop_fields["hop_slowest_ms"],
                hop_total_ms=hop_fields["hop_total_ms"],
                hop_agent_ms=hop_fields["hop_agent_ms"],
                hop_io_ms=hop_fields["hop_io_ms"],
                hop_budget_ms=hop_fields["hop_budget_ms"],
                reason="agent_work",
            )
        elif hop_fields["hop_wall_over_budget"]:
            # Slow because of documented external I/O (OCR/parse), not agent work:
            # reported, but it must not count as an agent-budget violation.
            logger.info(
                "agent.turn.slow_io",
                thread_id=thread_id,
                task_id=task_id,
                trace_id=trace_id,
                hop_total_ms=hop_fields["hop_total_ms"],
                hop_agent_ms=hop_fields["hop_agent_ms"],
                hop_io_ms=hop_fields["hop_io_ms"],
                hop_io_ms_by_kind=hop_fields["hop_io_ms_by_kind"],
                hop_budget_ms=hop_fields["hop_budget_ms"],
            )
        if tenant_key is not None:
            cost = sum(item.cost_usd for item in tokens.usages)  # type: ignore[attr-defined]
            await self._cost_budget.record_turn_cost(tenant_key=tenant_key, cost_usd=cost)

    async def load_dialog_window(self, *, thread_id: str) -> DialogTurnWindow:
        """Загружает окно диалога из хранилища."""
        if self._dialog_turn_store is None:
            return DialogTurnWindow(thread_id=thread_id, turns=(), limit=self._dialog_window_size)
        return await self._dialog_turn_store.list_recent_turns(
            thread_id=thread_id,
            limit=self._dialog_window_size,
        )

    async def refresh_scratchpad(self, *, thread_id: str, user_id: str | None = None) -> None:
        """Sync session notes from dialog so the next turn sees preferences immediately."""
        if self._scratchpad is None:
            return
        window = await self.load_dialog_window(thread_id=thread_id)
        await self._scratchpad.refresh_from_dialog(thread_id=thread_id, dialog=window, user_id=user_id)

    async def resolve_revision_user_text(self, *, thread_id: str, context: dict[str, object]) -> str:
        """Authoritative user text for quality revise: dialog turns, then session preview fallback."""
        window = await self.load_dialog_window(thread_id=thread_id)
        from_dialog = window.latest_user_content()
        if from_dialog:
            return from_dialog
        return str(context.get("effective_user_text") or context.get("last_user_text") or "").strip()

    async def finalize_formatted_state(
        self,
        final_state: AgentGraphState,
        *,
        text: str,
        thread_id: str,
        task_id: str,
        user_id: str | None,
        org_id: str | None,
        operation: str,
    ) -> FinalizedTurn:
        """Post-graph phase of one turn, inside the turn's log identity (C8b, I14).

        HITL minting, the assistant-turn write and the session/turn-state update all happen
        after ``graph.ainvoke`` returned, so the graph's binding is already gone. They belong
        to the same turn: without this scope their lines read as turnless requests and the
        card a turn minted could not be tied back to it (harness audit T15).
        """
        with bind_log_context(session_id=thread_id, turn_id=task_id):
            return await self._finalize_formatted_state_inner(
                final_state,
                text=text,
                thread_id=thread_id,
                task_id=task_id,
                user_id=user_id,
                org_id=org_id,
                operation=operation,
            )

    async def _finalize_formatted_state_inner(
        self,
        final_state: AgentGraphState,
        *,
        text: str,
        thread_id: str,
        task_id: str,
        user_id: str | None,
        org_id: str | None,
        operation: str,
    ) -> FinalizedTurn:
        """Attach HITL, persist assistant turn, update session after a graph run."""
        if self._attach_hitl_cards is None:
            msg = "IntentGraphRunner.bind_attach_hitl_cards must be called before finalize"
            raise RuntimeError(msg)

        formatted = _with_staged_mutation_card(final_state, final_state.get("formatted"))
        classification = final_state.get("classification")
        routing_intent = final_state.get("routing_intent")
        if routing_intent is not None:
            resolved_task_kind = routing_intent.task_kind
        elif isinstance(classification, IntentTaskResult) and classification.output is not None:
            resolved_task_kind = classification.output.task_kind
        else:
            resolved_task_kind = "clarification_needed"

        critic = final_state.get("critic")
        critic_summary = ""
        if critic is not None and critic.output is not None:
            critic_summary = critic.output.summary.strip()[:2000]

        from palatium_ai.application.orchestration import selectors as orch_selectors

        selected_strategy = orch_selectors.selected_strategy(final_state)
        # One resolution of the answer-body form per finished turn: the log line, the
        # persisted payload and the live SSE frame all read this value (050). The artifact
        # card is a client decision over it, so the three surfaces must not disagree.
        resolved_response_shape = str(orch_selectors.resolved_response_shape(final_state))
        resolved_requires_user_choice = (
            bool(getattr(routing_intent, "requires_user_choice", False)) if routing_intent is not None else False
        )
        resolved_underspec = (
            str(getattr(routing_intent, "underspecification_kind", "none") or "none") if routing_intent is not None else "none"
        )
        prior_context = getattr(routing_intent, "prior_context", None) if routing_intent is not None else None
        resolved_file_reference = (
            str(getattr(routing_intent, "file_reference", "none") or "none") if routing_intent is not None else "none"
        )
        resolved_clarify_answer_source = (
            bool(getattr(routing_intent, "clarify_answer_source", False)) if routing_intent is not None else False
        )
        resolved_answer_source = (
            str(getattr(routing_intent, "answer_source", "none") or "none") if routing_intent is not None else "none"
        )
        resolved_attachment_scope = str(orch_selectors.resolved_attachment_scope(final_state))
        execution = final_state.get("execution")
        execution_error = execution.error if execution is not None else None
        has_turn_attachments = bool((final_state.get("untrusted_context") or "").strip())
        has_thread_files = bool(final_state.get("has_thread_files"))

        # A graph gate may have minted the turn's card already (memory mutation): that
        # card is the only path to the side effect, so synthesized menus/review cards
        # must not replace it (020, 055). Off-graph pauses never reach this method.
        pre_minted_cards = isinstance(formatted, FormatterTaskResult) and bool(formatted.hitl_cards)
        if isinstance(formatted, FormatterTaskResult):
            if not pre_minted_cards:
                # Owner X3: the same answer to the same ask must not leave the process twice.
                # A staged mutation card is the only path to a side effect — never replace it.
                formatted = self._suppress_repeat(
                    formatted,
                    final_state=final_state,
                    text=text,
                    thread_id=thread_id,
                    task_id=task_id,
                    task_kind=resolved_task_kind,
                )
                formatted = await self._attach_hitl_cards(
                    formatted,
                    thread_id=thread_id,
                    task_id=task_id,
                    selected_strategy=selected_strategy,
                    task_kind=resolved_task_kind,
                    requires_user_choice=resolved_requires_user_choice,
                    underspecification_kind=resolved_underspec,
                    user_text=text,
                    prior_context=prior_context if isinstance(prior_context, str) else None,
                    user_id=user_id,
                    org_id=org_id,
                    has_turn_attachments=has_turn_attachments,
                    dialog=final_state.get("dialog_window"),
                    file_reference=resolved_file_reference,
                    execution_error=execution_error,
                    response_shape=resolved_response_shape,
                    clarify_answer_source=resolved_clarify_answer_source,
                    answer_source=resolved_answer_source,
                    has_thread_files=has_thread_files,
                )
                self._record_pending_file_choice(final_state, formatted)
                await self._export_answer_on_request(
                    formatted,
                    text=text,
                    thread_id=thread_id,
                    task_id=task_id,
                    user_id=user_id,
                )
            logger.info(
                "agent.turn.reasoning",
                thread_id=thread_id,
                turn_id=task_id,
                **turn_reasoning_fields(
                    final_state,
                    formatted,
                    selected_strategy=selected_strategy,
                    response_shape=resolved_response_shape,
                ),
            )
            self._emit_turn_trace(
                final_state,
                formatted,
                text=text,
                thread_id=thread_id,
                task_id=task_id,
            )
            # Owner Task 2: the final answer gets its digest here, where the text exists.
            self._log_answer_fingerprint(
                formatted,
                final_state=final_state,
                text=text,
                thread_id=thread_id,
                task_id=task_id,
            )
            from palatium_ai.core.observability.metrics import agent_metrics

            agent_metrics.record_answer_path(
                path=_answer_path_for_turn(final_state, formatted),
            )
            # W7b: diff is computed here, where the previous answer is already in hand
            # (dialog window), not in the Formatter — the agent must not grow a store
            # dependency (000). One computation feeds the payload and the caller.
            revision = turn_revision(formatted, final_state)
            if self._dialog_turn_store is not None and not is_turn_persistence_suppressed():
                await self._dialog_turn_store.append_turn(
                    thread_id=thread_id,
                    role="assistant",
                    content=assistant_turn_content(formatted),
                    task_id=task_id,
                    payload=assistant_turn_payload(
                        formatted,
                        revision=revision,
                        response_shape=resolved_response_shape,
                        answer_source=resolved_answer_source,
                        clarify_answer_source=resolved_clarify_answer_source,
                        attachment_scope=resolved_attachment_scope,
                    ),
                )
            await self.refresh_scratchpad(thread_id=thread_id, user_id=user_id)
            pinned_locale = (
                formatted.output.locale if formatted.output is not None else str(final_state.get("response_locale") or "und")
            )
            await self._session_service.touch_session(
                thread_id=thread_id,
                user_id=user_id,
                context_patch={
                    "last_operation": operation,
                    "last_task_id": task_id,
                    "last_task_kind": resolved_task_kind,
                    "last_status": formatted.status,
                    "requires_review": formatted.requires_review,
                    "last_response_preview": response_preview(formatted),
                    "hitl_card_ids": ",".join(card.card_id for card in formatted.hitl_cards),
                    "effective_user_text": session_user_text_preview(str(final_state.get("effective_user_text") or text)),
                    "last_critic_summary": critic_summary,
                    "response_locale": pinned_locale,
                },
                status="needs_review" if formatted.requires_review else "active",
            )
            await write_audit(
                conversation_id=thread_id,
                event="intent_process_completed",
                metadata={
                    "status": formatted.status,
                    "task_kind": resolved_task_kind,
                    "requires_review": str(formatted.requires_review),
                    "hitl_cards": str(len(formatted.hitl_cards)),
                    "operation": operation,
                },
            )
            if formatted.status == "success":
                # Memory write path ≠ answer path: still enqueue when HITL review is pending.
                await enqueue_turn_extract(
                    self._consolidation,
                    final_state,
                    thread_id=thread_id,
                    task_id=task_id,
                    user_id=user_id,
                    org_id=org_id,
                )
            return FinalizedTurn(
                result=formatted,
                revision=revision,
                response_shape=resolved_response_shape,
                answer_source=resolved_answer_source,
                clarify_answer_source=resolved_clarify_answer_source,
                attachment_scope=resolved_attachment_scope,
            )

        from palatium_ai.domain.hitl.copy import HitlCopyPolicy

        # Same locale axis the success path pins, read from the state the graph produced.
        failure_locale = str(final_state.get("response_locale") or "und") or "und"
        refusal = HitlCopyPolicy.answer_unavailable(locale=failure_locale)
        failure_result = FormatterTaskResult(
            task_id=task_id,
            agent_role="formatter",
            status="failure",
            confidence=0.0,
            requires_review=False,
            # F25: the turn owes an answer, not an empty result whose machine ``error`` the
            # client painted as the message body (live, hydrated and in the next turn's
            # context). The code stays on the result for logs/``last_error``.
            output=ContentDocument(
                locale=failure_locale or "und",
                title=refusal.title,
                blocks=(
                    HeadingBlock(level=2, text=refusal.heading, icon="shield"),
                    ParagraphBlock(text=refusal.body),
                ),
                meta=DocumentMeta(confidence=0.0, requires_review=False, source_refs=()),
            ),
            hitl_cards=(),
            error="formatter_output_missing",
        )
        await self._session_service.touch_session(
            thread_id=thread_id,
            context_patch={
                "last_operation": operation,
                "last_task_id": task_id,
                "last_task_kind": resolved_task_kind,
                "last_status": failure_result.status,
                "requires_review": failure_result.requires_review,
                "last_error": failure_result.error or "",
            },
            status="needs_review",
        )
        return FinalizedTurn(result=failure_result)
