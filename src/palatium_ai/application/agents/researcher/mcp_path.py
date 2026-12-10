# src/palatium_ai/application/agents/researcher/mcp_path.py

"""MCP capability pipeline for Researcher (resolve → HITL → invoke → synthesize)."""

from __future__ import annotations

import json

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal
from uuid import UUID

from langgraph.types import interrupt

from palatium_ai.application.agents.researcher.config import (
    CHUNK_NOTE_MAX_TOKENS,
    CHUNKED_SYNTHESIS_MAX_CHUNKS,
    READ_ATTACHMENT_OUTPUT_MAX_CHARS,
    SUMMARY_MAX_CHARS,
    researcher_completion_budget,
    researcher_llm_config,
    researcher_tool_output_budget,
)
from palatium_ai.application.agents.researcher.expand_repair import can_afford_expand_repair
from palatium_ai.application.agents.researcher.outcomes import failure_output, soft_empty_output
from palatium_ai.application.agents.researcher.parsing import (
    approval_granted,
    mcp_joined_text,
    mcp_payload_empty_kind,
    mcp_payload_is_empty,
    merge_attachment_read_outcomes,
    parse_researcher_output,
    redact_mcp_arguments,
    score_mcp_tool_confidence,
    summarize_mcp_content,
)
from palatium_ai.application.agents.researcher.prompts import (
    RESEARCHER_CHUNK_MAP_PROMPT,
    RESEARCHER_EDMS_SYSTEM_NOTE,
    RESEARCHER_SYSTEM_PROMPT,
)
from palatium_ai.application.agents.researcher.schema import ResearcherSynthesisWire
from palatium_ai.application.services.connector_tool_access import resolve_connector_tool_access
from palatium_ai.application.services.evidence_measure import (
    EVIDENCE_MAX_FINDINGS,
    findings_from_answer,
    mint_absent_gap_finding,
    worker_result_from_multi_sources,
    worker_result_from_sources,
)
from palatium_ai.application.services.evidence_verifier import MISSING_QUOTES_NOT_VERBATIM
from palatium_ai.application.services.tool_argument_builder import (
    ToolArgumentBuilder,
    ToolArgumentBuildError,
)
from palatium_ai.application.tools.executor import ToolExecutor, ToolRbacDenied
from palatium_ai.application.tools.mcp import (
    MCPToolCallOutcome,
    MCPToolCallParams,
    call_mcp_tool,
)
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.hop_timings import get_hop_collector
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.contracts import AgentContext
from palatium_ai.domain.agents.evidence import Finding, WorkerResult
from palatium_ai.domain.agents.messages import AgentOutput
from palatium_ai.domain.agents.researcher import (
    ATTACHMENT_REFERENCE_UNRESOLVED,
    EVIDENCE_EXCERPT_MAX_CHARS,
    MCP_EMPTY_CORPUS_RESULT,
    MCP_EMPTY_RESULT,
    MCP_SERVER_UNAVAILABLE,
    MCP_TOOL_ERROR,
    RESEARCHER_TOOL_ARGS_INVALID,
    ResearcherInput,
    ResearcherOutput,
)
from palatium_ai.domain.dialog.history import history_messages, limit_history_messages
from palatium_ai.domain.integrations.tool_access import (
    ConnectorToolAccess,
    connector_tool_requires_confirmation,
    is_connector_server,
)
from palatium_ai.domain.llm.models import ChatMessage, DocumentPart, ImagePart
from palatium_ai.domain.mcp.models import MCPToolDescriptor
from palatium_ai.domain.mcp.tool_errors import sed_answer_key
from palatium_ai.domain.mcp.tool_policy import (
    classify_risk_tier,
    classify_side_effect,
    requires_interrupt_before_call,
    resolve_platform_pin,
)
from palatium_ai.domain.memory.tool_output import strip_untrusted_tool_output, wrap_untrusted_tool_output
from palatium_ai.domain.policies.contact_disclosure import ContactDisclosurePolicy
from palatium_ai.domain.policies.document_synthesis import DocumentSynthesisPolicy
from palatium_ai.domain.policies.file_reference import FileReferencePolicy
from palatium_ai.domain.policies.hop_budget import HopBudgetPolicy
from palatium_ai.domain.policies.prompt_assembly import PromptAssemblyParts, PromptAssemblyPolicy
from palatium_ai.domain.policies.researcher_observation import ResearcherObservationPolicy
from palatium_ai.domain.policies.retrieval import RetrievalPolicy
from palatium_ai.domain.policies.search_query import (
    DOCUMENT_SEARCH_TOOLS,
    SearchQueryPolicy,
    attachment_titles,
)
from palatium_ai.domain.policies.task_class import TaskClassPolicy
from palatium_ai.domain.policies.turn_budget import BudgetExhaustedError
from palatium_ai.domain.policies.value_grounding import ValueGroundingPolicy

if TYPE_CHECKING:
    from palatium_ai.application.services.attachment_reference_resolver import (
        AttachmentReferenceResolver,
    )
    from palatium_ai.application.services.mcp_capabilities import MCPCapabilityIndex
    from palatium_ai.domain.agents.agent_config import AgentConfig
    from palatium_ai.domain.ports.connector_access import ConnectorToolAccessPort
    from palatium_ai.domain.ports.harness import HarnessPort
    from palatium_ai.domain.ports.mcp import MCPRegistryPort, McpToolCallRecorderPort

logger = get_logger(__name__)

#: Host-local tool that materialises a thread file's text (070).
_READ_ATTACHMENT_TOOL = "read_attachment"
_PLATFORM_SERVER = "platform"
#: Intent scope value meaning "every file of this dialog is in the ask" (055).
_PLURAL_READ_SCOPE = "all"
#: Ceiling on files read in one turn: the evidence still has to fit one prompt, and an
#: unbounded loop over a long-lived dialog is a latency/cost amplifier (050, 065).
_MAX_PLURAL_READ_FILES = 4
#: Floor per file so N-way divide of 12k does not starve every body (P2 living).
_MIN_PLURAL_PER_FILE_CHARS = 4_000
#: Shared pool for plural compare (above singular floor so 2–3 files stay readable).
_PLURAL_READ_POOL_CHARS = 24_000


@dataclass(frozen=True, slots=True)
class McpPathDeps:
    """Ports injected by ResearcherAgent for the MCP path (no ToolExecutor creation here)."""

    config: AgentConfig
    harness: HarnessPort
    mcp_registry: MCPRegistryPort
    capability_index: MCPCapabilityIndex
    tool_executor: ToolExecutor
    argument_builder: ToolArgumentBuilder
    mcp_tool_call_repository: McpToolCallRecorderPort | None
    agent_role: str
    #: Optional: required only for the thread file re-read path. Without it the
    #: worker refuses the re-read instead of letting the model invent a file id.
    file_reference_resolver: AttachmentReferenceResolver | None = None
    #: ADR 0033 (P5): opt-in bounded model-driven tool selection. Off is the shipped
    #: pipeline — the loop is only *offered* to a flag-on turn and can still decline.
    bounded_tool_selection: bool = False
    #: S4.4: права на инструменты коннекторов для пользователя сессии. Не подан —
    #: ни одного внешнего инструмента (fail-closed), доменные серверы не затрагиваются.
    connector_access: ConnectorToolAccessPort | None = None


async def _plural_read_ids(
    deps: McpPathDeps,
    task_input: object,
    context: AgentContext,
) -> tuple[UUID, ...] | None:
    """Ids for an explicit "read every file" ask; ``None`` keeps the single-file path.

    A single resolved candidate is not plural: the singular path already reads it, so
    the two paths never disagree about which file an ask targets. A failed plural
    resolution also falls through — the singular path owns the typed refusal and its
    user-facing copy.
    """
    task_input = _require_researcher_input(task_input)
    if task_input.context_packet.attachment_scope != _PLURAL_READ_SCOPE:
        return None
    resolver = deps.file_reference_resolver
    user_id = (context.user_id or "").strip()
    if resolver is None or not user_id or not context.thread_id:
        # No registry → the singular path owns the refusal (and its user-facing copy).
        return None
    resolution = await resolver.resolve(
        user_id=user_id,
        thread_id=context.thread_id,
        hint_text=_file_reference_hint(task_input),
        all_requested=True,
        turn_id=task_input.task_id,
    )
    total = len(resolution.attachment_ids)
    if total < 2:
        if resolution.status != "resolved":
            logger.info(
                "researcher.plural_read_unresolved",
                status=resolution.status,
                reason=resolution.reason,
                task_id=task_input.task_id,
            )
        return None
    if total > _MAX_PLURAL_READ_FILES:
        # Honest refuse — never silently drop files from an «all» compare (040 / alive).
        logger.warning(
            "researcher.plural_read_over_budget",
            resolved_count=total,
            budget=_MAX_PLURAL_READ_FILES,
            task_id=task_input.task_id,
        )
        return ()
    ids = resolution.attachment_ids
    logger.info(
        "researcher.plural_read_resolved",
        reason=resolution.reason,
        file_count=len(ids),
        task_id=task_input.task_id,
    )
    return ids


def _plural_per_file_chars(file_count: int, *, expand: bool = False) -> int:
    """Per-file max_chars for plural MinIO reads (pool + floor, optional hop expand)."""
    n = max(1, file_count)
    pool = _PLURAL_READ_POOL_CHARS * 2 if expand else _PLURAL_READ_POOL_CHARS
    divided = max(1, pool // n)
    floor = _MIN_PLURAL_PER_FILE_CHARS
    # Cap each slice so N×floor cannot silently blow the synthesis contract.
    return min(max(divided, floor), READ_ATTACHMENT_OUTPUT_MAX_CHARS * 2 if expand else READ_ATTACHMENT_OUTPUT_MAX_CHARS)


def _plural_read_over_budget_output(task_uuid: UUID) -> AgentOutput:
    """User-facing refuse when scope=all exceeds the per-turn attachment budget."""
    summary = (
        f"В диалоге слишком много файлов для одного сравнения за ход "
        f"(лимит {_MAX_PLURAL_READ_FILES}). Уточните, какие именно файлы сравнить "
        f"(назовите имена или отметьте на карточке), — иначе часть файлов была бы "
        f"молча пропущена."
    )
    return AgentOutput(
        task_id=task_uuid,
        status="partial",
        confidence=0.0,
        output=ResearcherOutput(
            summary=summary,
            confidence=0.0,
            sources_used=(),
            grounding_satisfied=False,
            grounding_degraded=True,
            cannot_answer_without_source=True,
        ),
        error_message="plural_read_over_budget",
    )


async def _execute_plural_read(
    deps: McpPathDeps,
    task_input: ResearcherInput,
    context: AgentContext,
    server_name: str,
    tool_name: str,
    attachment_ids: tuple[UUID, ...],
    mcp_registry: MCPRegistryPort,
    task_uuid: UUID,
    *,
    allow_unpinned: bool = False,
    image_parts: tuple[ImagePart, ...] = (),
    document_parts: tuple[DocumentPart, ...] = (),
    expand_budget: bool = False,
) -> AgentOutput:
    """Read N thread files, then synthesize once over the merged fences.

    The per-file character budget is a shared plural pool with a floor so N-way
    divide of the singular 12k cap does not starve every body (P2). Each read
    reports ``truncated`` itself, which keeps the loss visible to the model.

    Measurement keeps ``(attachment_id, body)`` per file so I1/I3 can attribute
    quotes correctly (P0 compare — never drop ids into unmeasured prose).
    """
    from palatium_ai.application.agents.researcher.parsing import (
        parse_read_attachment_output,
        unwrap_read_attachment_text,
    )

    user_id = (context.user_id or "").strip()
    per_file_chars = _plural_per_file_chars(len(attachment_ids), expand=expand_budget)
    outcomes: list[MCPToolCallOutcome] = []
    sources: list[tuple[UUID, str]] = []
    for attachment_id in attachment_ids:
        outcome_or_failure = await invoke_mcp_tool(
            deps,
            task_input,
            context,
            server_name,
            tool_name,
            {
                "attachment_id": str(attachment_id),
                "user_id": user_id,
                "max_chars": str(per_file_chars),
            },
            mcp_registry,
            task_uuid,
            allow_unpinned=allow_unpinned,
        )
        if isinstance(outcome_or_failure, AgentOutput):
            # One unreadable file must not void the comparison of the others.
            logger.warning(
                "researcher.plural_read_file_failed",
                attachment_id=str(attachment_id),
                task_id=str(task_uuid),
            )
            agent_metrics.record_error(deps.agent_role, "plural_read_file_failed")
            continue
        outcomes.append(outcome_or_failure)
        raw = mcp_joined_text(outcome_or_failure)
        body = unwrap_read_attachment_text(raw)
        # Prefer envelope id when present; fall back to the requested id.
        parsed = parse_read_attachment_output(raw)
        resolved_id = attachment_id
        if parsed is not None:
            try:
                resolved_id = UUID(parsed.attachment_id)
            except ValueError:
                resolved_id = attachment_id
        sources.append((resolved_id, body))
    if not outcomes:
        return failure_output(task_uuid, summary=None, error=MCP_TOOL_ERROR)
    merged = merge_attachment_read_outcomes(tuple(outcomes))
    # Unwrap to plain fences for synthesis (same as singular path).
    merged_text = unwrap_read_attachment_text(mcp_joined_text(merged))
    if not merged_text.strip():
        merged_text = "\n\n".join(text for _aid, text in sources if text.strip())
    outcome = MCPToolCallOutcome(content=[{"type": "text", "text": merged_text}])
    return await synthesize_mcp_output(
        deps,
        task_input,
        outcome,
        server_name=server_name,
        tool_name=tool_name,
        source=f"mcp:{server_name}.{tool_name}",
        task_uuid=task_uuid,
        image_parts=image_parts,
        document_parts=document_parts,
        attachment_id=None,
        attachment_sources=tuple(sources),
    )


def _max_tool_hops_for(task_input: ResearcherInput) -> int:
    """Per-intent observation ceiling from ``policy.yaml`` (P3 default 4)."""
    from typing import get_args

    from palatium_ai.application.orchestration.policy import turn_policy
    from palatium_ai.domain.policies.types import TaskKind

    kind = str(task_input.context_packet.task_kind)
    allowed = set(get_args(TaskKind))
    resolved: TaskKind = kind if kind in allowed else "knowledge_request"  # type: ignore[assignment]
    try:
        row = turn_policy(resolved)
    except Exception:  # noqa: BLE001 — fail closed to default ceiling
        return ResearcherObservationPolicy.max_tool_hops
    return int(row.max_tool_hops)


async def _maybe_edms_hydrate_after_search(
    deps: McpPathDeps,
    task_input: ResearcherInput,
    context: AgentContext,
    task_uuid: UUID,
    *,
    server_name: str,
    tool_name: str,
    raw_probe: str,
    image_parts: tuple[ImagePart, ...] = (),
    document_parts: tuple[DocumentPart, ...] = (),
) -> AgentOutput | None:
    """Hydrate a single search hit via get_* when the playbook requires it."""
    if server_name not in {"edms", "edms_stub"}:
        return None
    hydrate = ResearcherObservationPolicy.edms_hydrate_target(
        prior_tool=tool_name,
        tool_result=raw_probe,
        completed_hops=1,
        max_tool_hops=_max_tool_hops_for(task_input),
        user_text=task_input.context_packet.user_text,
    )
    if hydrate is None:
        return None
    next_tool, hydrate_args = hydrate
    return await _edms_hydrate_hop(
        deps,
        task_input,
        context,
        task_uuid,
        server_name=server_name,
        next_tool=next_tool,
        arguments=hydrate_args,
        prior_tool=(server_name, tool_name),
        image_parts=image_parts,
        document_parts=document_parts,
    )


async def _maybe_observation_second_hop(
    deps: McpPathDeps,
    task_input: ResearcherInput,
    context: AgentContext,
    task_uuid: UUID,
    *,
    first: AgentOutput,
    server_name: str,
    tool_name: str,
    raw_probe: str,
    image_parts: tuple[ImagePart, ...] = (),
    document_parts: tuple[DocumentPart, ...] = (),
) -> AgentOutput:
    """Truncated fence re-read or empty-knowledge → attachment world fallback."""
    hop_ceiling = _max_tool_hops_for(task_input)
    needs_reread = ResearcherObservationPolicy.needs_tool_reread(
        attached_files=task_input.context_packet.untrusted_context,
        tool_result=raw_probe,
        completed_hops=1,
        max_tool_hops=hop_ceiling,
    )
    needs_world_fallback = ResearcherObservationPolicy.should_attachment_world_fallback(
        answer_source=task_input.context_packet.answer_source,
        prior_tool=tool_name,
        empty_mcp=first.error_message in {MCP_EMPTY_RESULT, MCP_EMPTY_CORPUS_RESULT},
        completed_hops=1,
        max_tool_hops=hop_ceiling,
    )
    if not needs_reread and not needs_world_fallback:
        return first
    if needs_world_fallback:
        logger.info(
            "researcher.attachment_world_fallback",
            task_id=str(task_uuid),
            prior_tool=f"{server_name}.{tool_name}",
            answer_source=task_input.context_packet.answer_source,
        )
    second = await _observation_reread_hop(
        deps,
        task_input,
        context,
        task_uuid,
        prior_tool=(server_name, tool_name),
        image_parts=image_parts,
        document_parts=document_parts,
    )
    return second if second is not None else first


async def _edms_hydrate_hop(
    deps: McpPathDeps,
    task_input: ResearcherInput,
    context: AgentContext,
    task_uuid: UUID,
    *,
    server_name: str,
    next_tool: str,
    arguments: dict[str, object],
    prior_tool: tuple[str, str],
    image_parts: tuple[ImagePart, ...] = (),
    document_parts: tuple[DocumentPart, ...] = (),
) -> AgentOutput | None:
    """Second hop: get_employee / get_document after a single search hit (playbook)."""
    mcp_registry = deps.mcp_registry
    descriptor = await fetch_mcp_descriptor(deps, mcp_registry, server_name, next_tool, task_input.task_id)
    if descriptor is None:
        return None
    approval_failure = ensure_mcp_hitl_approval(
        deps,
        task_input,
        server_name,
        next_tool,
        descriptor,
        arguments,
        task_uuid,
    )
    if approval_failure is not None:
        return None
    outcome_or_failure = await invoke_mcp_tool(
        deps,
        task_input,
        context,
        server_name,
        next_tool,
        arguments,
        mcp_registry,
        task_uuid,
        allow_unpinned=resolve_platform_pin(descriptor, server_name=server_name) is None,
    )
    if isinstance(outcome_or_failure, AgentOutput):
        return None
    logger.info(
        "researcher.edms_hydrate_hop",
        task_id=str(task_uuid),
        prior_tool=f"{prior_tool[0]}.{prior_tool[1]}",
        next_tool=f"{server_name}.{next_tool}",
    )
    return await mcp_outcome_to_output(
        deps,
        task_input,
        outcome_or_failure,
        server_name,
        next_tool,
        task_uuid,
        image_parts=image_parts,
        document_parts=document_parts,
        clear_attached_files=True,
    )


async def _observation_reread_hop(
    deps: McpPathDeps,
    task_input: ResearcherInput,
    context: AgentContext,
    task_uuid: UUID,
    *,
    prior_tool: tuple[str, str],
    image_parts: tuple[ImagePart, ...] = (),
    document_parts: tuple[DocumentPart, ...] = (),
) -> AgentOutput | None:
    """Second hop: storage re-read when the first evidence body was truncated (065).

    Tool-result clearing: only the second hop body is synthesized — the first truncated
    payload is dropped (Anthropic tool-result clearing pattern).

    P2: when Continuity asked for every thread file, the repair hop must re-read the
    whole set with an expanded plural pool — not a singular ``attachment_id`` slice.
    """
    mcp_registry = deps.mcp_registry
    descriptor = await fetch_mcp_descriptor(deps, mcp_registry, _PLATFORM_SERVER, _READ_ATTACHMENT_TOOL, task_input.task_id)
    if descriptor is None:
        return None
    plural_ids = await _plural_read_ids(deps, task_input, context)
    if plural_ids is not None and len(plural_ids) >= 2:
        logger.info(
            "researcher.observation_reread_hop_plural",
            task_id=str(task_uuid),
            prior_tool=f"{prior_tool[0]}.{prior_tool[1]}",
            file_count=len(plural_ids),
        )
        return await _execute_plural_read(
            deps,
            task_input,
            context,
            _PLATFORM_SERVER,
            _READ_ATTACHMENT_TOOL,
            plural_ids,
            mcp_registry,
            task_uuid,
            allow_unpinned=resolve_platform_pin(descriptor, server_name=_PLATFORM_SERVER) is None,
            image_parts=image_parts,
            document_parts=document_parts,
            expand_budget=True,
        )
    args_or_failure = await _build_file_reread_arguments(deps, task_input, context, _READ_ATTACHMENT_TOOL, task_uuid)
    if isinstance(args_or_failure, AgentOutput):
        return None
    # Raise the slice for the second hop so middle-of-doc asks can land.
    arguments = dict(args_or_failure)
    try:
        current_max = int(str(arguments.get("max_chars") or "32000"))
    except ValueError:
        current_max = 32_000
    arguments["max_chars"] = str(min(max(current_max * 2, 48_000), 100_000))
    approval_failure = ensure_mcp_hitl_approval(
        deps,
        task_input,
        _PLATFORM_SERVER,
        _READ_ATTACHMENT_TOOL,
        descriptor,
        arguments,
        task_uuid,
    )
    if approval_failure is not None:
        return None
    outcome_or_failure = await invoke_mcp_tool(
        deps,
        task_input,
        context,
        _PLATFORM_SERVER,
        _READ_ATTACHMENT_TOOL,
        arguments,
        mcp_registry,
        task_uuid,
        allow_unpinned=resolve_platform_pin(descriptor, server_name=_PLATFORM_SERVER) is None,
    )
    if isinstance(outcome_or_failure, AgentOutput):
        return None
    logger.info(
        "researcher.observation_reread_hop",
        task_id=str(task_uuid),
        prior_tool=f"{prior_tool[0]}.{prior_tool[1]}",
        max_chars=arguments.get("max_chars"),
    )
    return await mcp_outcome_to_output(
        deps,
        task_input,
        outcome_or_failure,
        _PLATFORM_SERVER,
        _READ_ATTACHMENT_TOOL,
        task_uuid,
        image_parts=image_parts,
        document_parts=document_parts,
        # Drop first-hop body from the synthesis prompt (tool-result clearing).
        clear_attached_files=True,
    )


async def _build_file_reread_arguments(
    deps: McpPathDeps,
    task_input: ResearcherInput,
    context: AgentContext,
    tool_name: str,
    task_uuid: UUID,
) -> dict[str, object] | AgentOutput:
    """Deterministic args for a thread file re-read (070, 020).

    The model never picks the file. Prefer UUIDs already present in this turn's
    truncated/NOTICE fences (JIT, Context Circulation); otherwise resolve via
    ``AttachmentReferenceResolver``. Any failure is a typed refusal — never a guess.
    """
    from palatium_ai.domain.attachments.citations import attachment_ids_from_untrusted_context

    user_id = (context.user_id or "").strip()
    fence_ids = attachment_ids_from_untrusted_context(task_input.context_packet.untrusted_context)
    if fence_ids and user_id:
        # Same-turn truncated fence already names the file — skip name-based resolve.
        logger.info(
            "researcher.file_reference_from_fence",
            task_id=task_input.task_id,
            attachment_id=fence_ids[0],
            fence_count=len(fence_ids),
        )
        return {"attachment_id": fence_ids[0], "user_id": user_id}

    resolver = deps.file_reference_resolver
    if resolver is None or not user_id or not context.thread_id:
        logger.warning(
            "researcher.file_reference_unavailable",
            tool=f"{_PLATFORM_SERVER}.{tool_name}",
            task_id=task_input.task_id,
            user_id_bound=bool(user_id),
            thread_id_bound=bool(context.thread_id),
        )
        agent_metrics.record_error(deps.agent_role, "file_reference_unavailable")
        return failure_output(
            task_uuid,
            summary=(
                "Не удалось получить доступ к файлу из хранилища. Загрузите файл в этот диалог — и я разберу его содержимое."
            ),
            error=ATTACHMENT_REFERENCE_UNRESOLVED,
        )

    resolution = await resolver.resolve(
        user_id=user_id,
        thread_id=context.thread_id,
        hint_text=_file_reference_hint(task_input),
        turn_id=task_input.task_id,
    )
    if resolution.attachment_id is None:
        logger.info(
            "researcher.file_reference_unresolved",
            status=resolution.status,
            reason=resolution.reason,
            task_id=task_input.task_id,
        )
        agent_metrics.record_error(deps.agent_role, f"file_reference_{resolution.status}")
        return failure_output(
            task_uuid,
            summary=FileReferencePolicy.refusal_message(resolution),
            error=ATTACHMENT_REFERENCE_UNRESOLVED,
        )
    return {"attachment_id": str(resolution.attachment_id), "user_id": user_id}


def _file_reference_hint(task_input: ResearcherInput) -> str:
    """Text the resolver may read a file name from: the user's own ask only.

    Assistant prose (``prior_context``) and extracted memory hints are NOT
    evidence of which file the user meant. The previous answer routinely says
    «обращение», «документ», «кодекс» in ordinary prose; feeding it here made a
    bare word resolve to an unrelated thread file and read it (cross-file
    bleed, 055/020). User asks that do not name a file fall through to the
    ``ambiguous`` refusal → file-choice card instead of a silent wrong read.
    """
    return task_input.context_packet.user_text


def _require_researcher_input(task_input: object) -> ResearcherInput:
    if not isinstance(task_input, ResearcherInput):
        msg = f"expected ResearcherInput, got {type(task_input).__name__}"
        raise TypeError(msg)
    return task_input


def _hop_blocks_last_resort(tool_name: str, *, agent_role: str) -> bool:
    """True when hop budget forbids binding a last-resort retrieval tool."""
    if not RetrievalPolicy.is_last_resort_tool(tool_name):
        return False
    hop = get_hop_collector()
    if hop is None:
        return False
    decision = HopBudgetPolicy.should_skip_last_resort_retrieval(
        hop_total_ms=hop.agent_ms(),
        budget_ms=hop.budget_ms,
    )
    if not decision.degrade:
        return False
    agent_metrics.record_node_execution(agent_role, f"hop_budget_skip_{tool_name}")
    logger.info(
        "researcher.hop_budget_skip_last_resort",
        tool_name=tool_name,
        reason=decision.reason,
        hop_agent_ms=hop.agent_ms(),
        hop_budget_ms=hop.budget_ms,
    )
    return True


async def _maybe_plural_read_path(
    deps: McpPathDeps,
    task_input: ResearcherInput,
    context: AgentContext,
    server_name: str,
    tool_name: str,
    descriptor: MCPToolDescriptor,
    mcp_registry: MCPRegistryPort,
    task_uuid: UUID,
    *,
    image_parts: tuple[ImagePart, ...],
    document_parts: tuple[DocumentPart, ...],
) -> AgentOutput | None:
    """Explicit scope=all → one read per file (or honest over-budget refuse)."""
    if (server_name, tool_name) != (_PLATFORM_SERVER, _READ_ATTACHMENT_TOOL):
        return None
    plural_ids = await _plural_read_ids(deps, task_input, context)
    if plural_ids is None:
        return None
    if len(plural_ids) == 0:
        return _plural_read_over_budget_output(task_uuid)
    return await _execute_plural_read(
        deps,
        task_input,
        context,
        server_name,
        tool_name,
        plural_ids,
        mcp_registry,
        task_uuid,
        allow_unpinned=resolve_platform_pin(descriptor, server_name=server_name) is None,
        image_parts=image_parts,
        document_parts=document_parts,
    )


async def execute_mcp_capability(
    deps: McpPathDeps,
    task_input: object,
    context: AgentContext,
    task_uuid: UUID,
    *,
    image_parts: tuple[ImagePart, ...] = (),
    document_parts: tuple[DocumentPart, ...] = (),
) -> AgentOutput | None:
    task_input = _require_researcher_input(task_input)
    mcp_registry = deps.mcp_registry

    bounded = await _try_bounded_path(
        deps,
        task_input,
        context,
        task_uuid,
        image_parts=image_parts,
        document_parts=document_parts,
    )
    if bounded is not None:
        return bounded

    connection_access = await resolve_connector_tool_access(deps.connector_access, user_id=context.user_id)
    binding = await resolve_mcp_tool_binding(
        deps,
        task_input,
        allowed_servers=connection_access.allowed_servers,
    )
    if binding is None:
        return _missing_binding_output(deps, task_input, task_uuid)
    server_name, tool_name = binding

    blocked = _blocked_connector_output(
        deps,
        task_input,
        task_uuid,
        connection_access,
        server_name=server_name,
        tool_name=tool_name,
    )
    if blocked is not None:
        return blocked

    descriptor = await fetch_mcp_descriptor(deps, mcp_registry, server_name, tool_name, task_input.task_id)
    if descriptor is None:
        return None

    plural_out = await _maybe_plural_read_path(
        deps,
        task_input,
        context,
        server_name,
        tool_name,
        descriptor,
        mcp_registry,
        task_uuid,
        image_parts=image_parts,
        document_parts=document_parts,
    )
    if plural_out is not None:
        return plural_out

    args_or_failure = await build_mcp_tool_arguments(deps, task_input, context, server_name, tool_name, descriptor, task_uuid)
    if isinstance(args_or_failure, AgentOutput):
        return args_or_failure
    arguments = args_or_failure

    approval_failure = ensure_mcp_hitl_approval(deps, task_input, server_name, tool_name, descriptor, arguments, task_uuid)
    if approval_failure is not None:
        return approval_failure

    outcome_or_failure = await invoke_mcp_tool(
        deps,
        task_input,
        context,
        server_name,
        tool_name,
        arguments,
        mcp_registry,
        task_uuid,
        allow_unpinned=resolve_platform_pin(descriptor, server_name=server_name) is None,
    )
    if isinstance(outcome_or_failure, AgentOutput):
        return outcome_or_failure

    # Bounded observation loop (policy.yaml max_tool_hops, default 4): EDMS hydrate / reread.
    raw_probe = mcp_joined_text(outcome_or_failure)
    hydrated = await _maybe_edms_hydrate_after_search(
        deps,
        task_input,
        context,
        task_uuid,
        server_name=server_name,
        tool_name=tool_name,
        raw_probe=raw_probe,
        image_parts=image_parts,
        document_parts=document_parts,
    )
    if hydrated is not None:
        return hydrated

    first = await mcp_outcome_to_output(
        deps,
        task_input,
        outcome_or_failure,
        server_name,
        tool_name,
        task_uuid,
        image_parts=image_parts,
        document_parts=document_parts,
    )
    return await _maybe_observation_second_hop(
        deps,
        task_input,
        context,
        task_uuid,
        first=first,
        server_name=server_name,
        tool_name=tool_name,
        raw_probe=raw_probe,
        image_parts=image_parts,
        document_parts=document_parts,
    )


def _missing_binding_output(
    deps: McpPathDeps,
    task_input: ResearcherInput,
    task_uuid: UUID,
) -> AgentOutput | None:
    """План требовал внешних данных, а подходящего инструмента нет.

    ``None`` — это нормальный «несвязанный» ход (ответит LLM-путь). Но если MCP обязателен
    (``requires_mcp``), а сервер отвечал ошибкой, честный ответ — назвать недоступный модуль,
    а не писать прозу от модели (Level 5 degradation, 055).
    """
    if not (deps.capability_index.degraded_servers() and task_input.context_packet.requires_mcp):
        return None
    logger.warning(
        "researcher.mcp_degraded_no_binding",
        task_id=task_input.task_id,
        degraded_servers=list(deps.capability_index.degraded_servers()),
    )
    agent_metrics.record_error(deps.agent_role, "mcp_server_unavailable")
    return failure_output(task_uuid, summary=None, error=MCP_SERVER_UNAVAILABLE)


def _blocked_connector_output(
    deps: McpPathDeps,
    task_input: ResearcherInput,
    task_uuid: UUID,
    connection_access: ConnectorToolAccess,
    *,
    server_name: str,
    tool_name: str,
) -> AgentOutput | None:
    """S4.4: отказ по связи коннектора — типизированный ответ, а не попытка вызова.

    План мог быть построен в прошлом ходе (или в checkpoint), когда аккаунт был
    подключён. Состояние связи проверяется заново перед каждым вызовом: без этого
    повтор прочитал бы «разрешённый» план и вызвал инструмент без действующего доступа.
    """
    reason = connection_access.blocked_reason(server_name)
    if reason is None:
        return None
    logger.info(
        "researcher.connector_blocked",
        task_id=task_input.task_id,
        server_name=server_name,
        tool_name=tool_name,
        reason=reason,
    )
    agent_metrics.record_error(deps.agent_role, reason)
    return failure_output(task_uuid, summary=None, error=reason)


async def _try_bounded_path(
    deps: McpPathDeps,
    task_input: object,
    context: AgentContext,
    task_uuid: UUID,
    *,
    image_parts: tuple[ImagePart, ...] = (),
    document_parts: tuple[DocumentPart, ...] = (),
) -> AgentOutput | None:
    """ADR 0033: offer the turn to the bounded loop; ``None`` = the pipeline answers.

    The import is local on purpose: ``bounded_loop`` drives this module's own call seam
    (``invoke_mcp_tool`` / ``mcp_outcome_to_output``), so a module-level import would be a
    cycle. The flag is read from the injected deps, never from the environment here.
    """
    if not deps.bounded_tool_selection:
        return None
    from palatium_ai.application.agents.researcher.bounded_loop import try_bounded_tool_loop

    return await try_bounded_tool_loop(
        deps,
        task_input,
        context,
        task_uuid,
        image_parts=image_parts,
        document_parts=document_parts,
    )


async def resolve_mcp_tool_binding(
    deps: McpPathDeps,
    task_input: object,
    *,
    allowed_servers: frozenset[str] | None = None,
) -> tuple[str, str] | None:
    task_input = _require_researcher_input(task_input)
    execution_plan = task_input.context_packet.execution_plan
    local_retrieval_empty = task_input.context_packet.local_retrieval_empty
    if execution_plan.requires_tool_call:
        if execution_plan.server_name is None or execution_plan.tool_name is None:
            return None
        gate = RetrievalPolicy.may_bind_tool(
            tool_name=execution_plan.tool_name,
            local_retrieval_empty=local_retrieval_empty,
        )
        if not gate.allowed:
            return None
        if _hop_blocks_last_resort(execution_plan.tool_name, agent_role=deps.agent_role):
            return None
        return execution_plan.server_name, execution_plan.tool_name

    try:
        binding = await deps.capability_index.resolve_best(
            task_text=task_input.context_packet.user_text,
            requested_capabilities=task_input.context_packet.candidate_capabilities,
            local_retrieval_empty=local_retrieval_empty,
            allowed_servers=allowed_servers,
        )
    except Exception:
        logger.exception("capability index resolve failed", task_id=task_input.task_id)
        agent_metrics.record_error(deps.agent_role, "capability_index_failure")
        return None

    if binding is None:
        return None
    if _hop_blocks_last_resort(binding.tool_name, agent_role=deps.agent_role):
        return None
    return binding.server_name, binding.tool_name


async def fetch_mcp_descriptor(
    deps: McpPathDeps,
    mcp_registry: MCPRegistryPort,
    server_name: str,
    tool_name: str,
    task_id: str,
) -> MCPToolDescriptor | None:
    try:
        descriptor = await mcp_registry.get_tool(server_name, tool_name)
    except Exception:
        logger.exception(
            "mcp_registry.get_tool failed",
            server_name=server_name,
            tool_name=tool_name,
            task_id=task_id,
        )
        agent_metrics.record_error(deps.agent_role, "registry_failure")
        return None
    return descriptor


def _retrieval_query_text(task_input: ResearcherInput, *, tool_name: str) -> str:
    """Ask text handed to the argument builder: no platform-added file name (G2, step 2).

    ``search_documents`` / ``search_knowledge`` take a free-text query over the corpus.
    When Contextualizer or the thread-file inheritance folded an attachment title into
    the ask, that title became the query and the corpus answered «ничего не найдено»
    while the file sat in the thread. Names the person typed this turn stay: those are
    their words, not an addition. An ask that is nothing but the title keeps the title —
    stripping it would leave nothing to search (that ask is a read, step 5's path).
    """
    packet = task_input.context_packet
    if tool_name not in DOCUMENT_SEARCH_TOOLS:
        return packet.user_text
    scoped = SearchQueryPolicy.for_retrieval(
        query_text=packet.user_text,
        raw_user_text=task_input.raw_user_text,
        attachment_titles=attachment_titles(packet.untrusted_context),
    )
    if not scoped.changed:
        return packet.user_text
    logger.info(
        "search.query_without_attachment_title",
        tool_name=tool_name,
        task_id=task_input.task_id,
        removed=len(scoped.removed),
        query_chars=len(scoped.text),
        empty_after_strip=not scoped.text,
    )
    return scoped.text or packet.user_text


async def build_mcp_tool_arguments(
    deps: McpPathDeps,
    task_input: object,
    context: AgentContext,
    server_name: str,
    tool_name: str,
    descriptor: MCPToolDescriptor,
    task_uuid: UUID,
) -> dict[str, object] | AgentOutput:
    task_input = _require_researcher_input(task_input)
    if server_name == _PLATFORM_SERVER and tool_name == _READ_ATTACHMENT_TOOL:
        return await _build_file_reread_arguments(deps, task_input, context, tool_name, task_uuid)
    user_text = _retrieval_query_text(task_input, tool_name=tool_name)
    try:
        return await deps.argument_builder.build_arguments(
            descriptor=descriptor,
            user_text=user_text,
            route_plan=task_input.context_packet.route_plan,
            task_kind=task_input.context_packet.task_kind,
            candidate_capabilities=task_input.context_packet.candidate_capabilities,
            conversation_id=context.thread_id,
        )
    except ToolArgumentBuildError as exc:
        logger.warning(
            "args build failed",
            server_name=server_name,
            tool_name=tool_name,
            task_id=task_input.task_id,
            error=str(exc),
        )
        agent_metrics.record_error(deps.agent_role, "ToolArgumentBuildError")
        return failure_output(
            task_uuid,
            summary=(f"Could not build valid arguments for MCP tool {server_name}.{tool_name}. No tool call was executed."),
            error=RESEARCHER_TOOL_ARGS_INVALID,
        )
    except Exception:
        logger.exception(
            "unexpected error building args",
            server_name=server_name,
            tool_name=tool_name,
            task_id=task_input.task_id,
        )
        agent_metrics.record_error(deps.agent_role, "args_build_unexpected")
        return failure_output(
            task_uuid,
            summary=(f"Could not build valid arguments for MCP tool {server_name}.{tool_name}. No tool call was executed."),
            error=RESEARCHER_TOOL_ARGS_INVALID,
        )


def ensure_mcp_hitl_approval(
    deps: McpPathDeps,
    task_input: object,
    server_name: str,
    tool_name: str,
    descriptor: MCPToolDescriptor,
    arguments: dict[str, object],
    task_uuid: UUID,
) -> AgentOutput | None:
    task_input = _require_researcher_input(task_input)
    try:
        # S4.4: чтение из коннектора подтверждения не требует — это решает платформенный
        # каталог коннекторов (``connector_tool_requires_confirmation``), а не сам сервер.
        # Всё, что каталог не узнал как чтение (send/create/delete/upload и любое
        # незнакомое имя), идёт по общему HITL-пути ниже и без подтверждения не выполняется.
        if is_connector_server(server_name) and not connector_tool_requires_confirmation(
            server_name=server_name,
            tool_name=tool_name,
        ):
            logger.info(
                "researcher.connector_read_no_hitl",
                task_id=task_input.task_id,
                server_name=server_name,
                tool_name=tool_name,
            )
            return None

        side_effect = classify_side_effect(descriptor, server_name=server_name)
        risk_tier = classify_risk_tier(descriptor, side_effect=side_effect, server_name=server_name)
        pin = resolve_platform_pin(descriptor, server_name=server_name)

        if not requires_interrupt_before_call(side_effect, pin=pin):
            return None

        decision = interrupt(
            {
                "kind": "mcp_tool_approval",
                "server_name": server_name,
                "tool_name": tool_name,
                "side_effect": side_effect,
                "risk_tier": risk_tier,
                "arguments": redact_mcp_arguments(arguments),
                "irreversible": pin.irreversible if pin is not None else False,
            }
        )
        if approval_granted(decision):
            from palatium_ai.domain.mcp.hitl_idempotency import inject_hitl_idempotency_key

            inject_hitl_idempotency_key(
                arguments,
                resume=decision,
                input_schema=descriptor.input_schema,
            )
            return None
        return failure_output(
            task_uuid,
            summary=(f"MCP tool {server_name}.{tool_name} was not approved (side_effect={side_effect})."),
            error="MCP tool call denied by human approval",
        )
    except Exception:
        logger.exception(
            "risk classification / HITL approval failed",
            server_name=server_name,
            tool_name=tool_name,
            task_id=task_input.task_id,
        )
        agent_metrics.record_error(deps.agent_role, "risk_or_hitl_failure")
        return failure_output(
            task_uuid,
            summary=(f"MCP tool {server_name}.{tool_name} could not be prepared for execution. No tool call was executed."),
            error="MCP tool risk/approval stage failed",
        )


async def invoke_mcp_tool(
    deps: McpPathDeps,
    task_input: object,
    context: AgentContext,
    server_name: str,
    tool_name: str,
    arguments: dict[str, object],
    mcp_registry: MCPRegistryPort,
    task_uuid: UUID,
    *,
    allow_unpinned: bool = False,
) -> MCPToolCallOutcome | AgentOutput:
    task_input = _require_researcher_input(task_input)
    params = MCPToolCallParams(
        server_name=server_name,
        tool_name=tool_name,
        arguments=arguments,
        actor_user_id=(context.user_id or "").strip(),
        actor_org_id=(context.org_id or "").strip(),
        actor_thread_id=context.thread_id,
        allow_unpinned=allow_unpinned,
    )

    async def _handle(payload: MCPToolCallParams) -> MCPToolCallOutcome:
        return await call_mcp_tool(
            payload,
            mcp_registry,
            conversation_id=context.thread_id,
            repository=deps.mcp_tool_call_repository,
        )

    try:
        outcome = await deps.tool_executor.try_execute(
            "mcp.call",
            params,
            _handle,
            context=context,
        )
    except Exception:
        logger.exception(
            "tool executor failed",
            server_name=server_name,
            tool_name=tool_name,
            task_id=task_input.task_id,
        )
        agent_metrics.record_error(deps.agent_role, "tool_executor_failure")
        return failure_output(
            task_uuid,
            summary=(f"MCP tool {server_name}.{tool_name} execution failed. No tool result was produced."),
            error="MCP tool call execution failed",
        )

    if isinstance(outcome, ToolRbacDenied):
        agent_metrics.record_error(deps.agent_role, "ToolRbacDenied")
        return failure_output(
            task_uuid,
            summary=(f"MCP tool {server_name}.{tool_name} was denied by RBAC. No tool call was executed."),
            error=outcome.message or "tool RBAC denied",
        )

    return outcome


def _read_attachment_id(
    outcome: MCPToolCallOutcome,
    *,
    server_name: str,
    tool_name: str,
) -> UUID | None:
    """Attachment id from a singular ``read_attachment`` envelope, else ``None``.

    Reader metadata, not model output: the id is read from the frozen tool envelope (070) so
    an ``Evidence`` can point at the file the body actually came from. Plural reads return
    ``None`` — there is no single attachment to cite, and picking the first would misattribute.
    """
    if server_name != _PLATFORM_SERVER or tool_name != _READ_ATTACHMENT_TOOL:
        return None
    from palatium_ai.application.agents.researcher.parsing import parse_read_attachment_output

    for item in outcome.content:
        text = item.get("text")
        if not isinstance(text, str) or not text:
            continue
        parsed = parse_read_attachment_output(text)
        if parsed is None:
            continue
        try:
            return UUID(parsed.attachment_id)
        except ValueError:
            return None
    return None


async def mcp_outcome_to_output(
    deps: McpPathDeps,
    task_input: object,
    outcome: MCPToolCallOutcome,
    server_name: str,
    tool_name: str,
    task_uuid: UUID,
    *,
    image_parts: tuple[ImagePart, ...] = (),
    document_parts: tuple[DocumentPart, ...] = (),
    clear_attached_files: bool = False,
) -> AgentOutput:
    from palatium_ai.application.agents.researcher.parsing import (
        merge_attachment_read_outcomes,
        unwrap_read_attachment_text,
    )

    task_input = _require_researcher_input(task_input)
    # The envelope carrying ``attachment_id`` is replaced by the merged fence below, so the
    # reader metadata has to be lifted *before* the merge (I1 needs a real id, not a guess).
    read_attachment_id = _read_attachment_id(outcome, server_name=server_name, tool_name=tool_name)
    # Singular read_attachment must unwrap the JSON envelope the same way plural
    # reads do — otherwise verbatim/Formatter passthrough leaks the tool JSON.
    if server_name == _PLATFORM_SERVER and tool_name == _READ_ATTACHMENT_TOOL:
        outcome = merge_attachment_read_outcomes((outcome,))
    raw = mcp_joined_text(outcome)
    if sed_answer_key(outcome.error_code) is not None:
        # The adapter reported a functional failure inside a successful envelope
        # (missing/expired SED bearer, 403, timeout…). The turn must end with catalog
        # copy for that code, never with a synthesized answer over an error body and
        # never with the adapter's English sentence (owner step 1.9).
        logger.warning(
            "researcher.mcp_sed_error",
            tool=f"{server_name}.{tool_name}",
            task_id=str(task_uuid),
            error_code=str(outcome.error_code),
        )
        return failure_output(task_uuid, summary=None, error=str(outcome.error_code))
    if outcome.error_code == "server_unavailable":
        logger.warning(
            "researcher.mcp_server_unavailable",
            tool=f"{server_name}.{tool_name}",
            task_id=str(task_uuid),
        )
        return failure_output(task_uuid, summary=None, error=MCP_SERVER_UNAVAILABLE)
    if outcome.is_error:
        return failure_output(task_uuid, summary=None, error=MCP_TOOL_ERROR)
    if mcp_payload_is_empty(raw):
        empty_kind = mcp_payload_empty_kind(raw)
        logger.warning(
            "researcher.mcp_empty_result",
            tool=f"{server_name}.{tool_name}",
            task_id=str(task_uuid),
            empty_kind=empty_kind,
        )
        return soft_empty_output(
            task_uuid,
            error=MCP_EMPTY_CORPUS_RESULT if empty_kind == "empty_corpus" else MCP_EMPTY_RESULT,
        )
    source = f"mcp:{server_name}.{tool_name}"
    # Singular ``read_attachment``: seal only when the plan/capability says the body
    # *is* the answer (verbatim_extraction → direct_tool_call). Analysis asks use
    # retrieve_then_reason and must synthesize — otherwise Formatter dumps the
    # whole contract into chat (055). Plural ``attachment_scope=all`` always
    # synthesizes. Sealing still blocks «файл пуст» over a real fence (W10.2).
    if server_name == _PLATFORM_SERVER and tool_name == _READ_ATTACHMENT_TOOL:
        body = unwrap_read_attachment_text(raw)
        if task_input.context_packet.attachment_scope != _PLURAL_READ_SCOPE and _verbatim_requested(task_input):
            return _verbatim_mcp_output(
                body,
                source=source,
                task_uuid=task_uuid,
                confidence_threshold=deps.config.confidence_threshold,
                attachment_id=read_attachment_id,
                user_text=task_input.raw_user_text or task_input.context_packet.user_text,
            )
        outcome = MCPToolCallOutcome(content=[{"type": "text", "text": body}])
    if _verbatim_requested(task_input):
        return _verbatim_mcp_output(
            raw,
            source=source,
            task_uuid=task_uuid,
            confidence_threshold=deps.config.confidence_threshold,
            user_text=task_input.raw_user_text or task_input.context_packet.user_text,
        )
    return await synthesize_mcp_output(
        deps,
        task_input,
        outcome,
        server_name=server_name,
        tool_name=tool_name,
        source=source,
        task_uuid=task_uuid,
        image_parts=image_parts,
        document_parts=document_parts,
        clear_attached_files=clear_attached_files,
        attachment_id=read_attachment_id,
    )


async def synthesize_mcp_output(  # noqa: C901 — P4 unread/gap branches share one synthesis seam
    deps: McpPathDeps,
    task_input: ResearcherInput,
    outcome: MCPToolCallOutcome,
    *,
    server_name: str,
    tool_name: str,
    source: str,
    task_uuid: UUID,
    image_parts: tuple[ImagePart, ...] = (),
    document_parts: tuple[DocumentPart, ...] = (),
    clear_attached_files: bool = False,
    attachment_id: UUID | None = None,
    attachment_sources: tuple[tuple[UUID, str], ...] = (),
) -> AgentOutput:
    """Second agent-loop step: the tool body stays in the prompt, the model writes summary.

    ``attachment_id`` is reader metadata lifted from the ``read_attachment`` envelope before it was
    merged into a fence. Without it the answer's ``findings`` could not be checked against the file
    (I1/I3) — and with it the check is arithmetic, not trust.

    ``attachment_sources`` is the plural-compare SoT: one ``(id, body)`` per successful read.
    When set, measurement attributes quotes per file instead of leaving the turn unmeasured.
    """
    body = mcp_joined_text(outcome)
    if attachment_sources and not body.strip():
        body = "\n\n".join(text for _aid, text in attachment_sources if text.strip())
    budget_chars = researcher_tool_output_budget(
        server_name=server_name,
        tool_name=tool_name,
        default_max_chars=task_input.mcp_tool_output_max_chars,
    )
    fenced = summarize_mcp_content(
        outcome,
        max_chars=budget_chars,
        server_name=server_name,
        tool_name=tool_name,
    )
    # A document longer than one prompt is read part by part, never from its first
    # 12k chars only — otherwise recommendations describe the wrong section (065).
    map_evidence = await _map_evidence_notes(
        deps,
        task_input,
        body,
        budget_chars=budget_chars,
        source=source,
        task_uuid=task_uuid,
        attachment_id=attachment_id,
        attachment_sources=attachment_sources,
    )
    notes = map_evidence.notes if map_evidence is not None else None
    evidence_excerpt = (notes or fenced)[:EVIDENCE_EXCERPT_MAX_CHARS]
    tool_result = wrap_untrusted_tool_output(notes, source=f"{source}:notes") if notes else fenced
    llm_config = researcher_llm_config(
        deps.config,
        strategy=task_input.context_packet.execution_plan.strategy,
        composer_mode=task_input.context_packet.composer_mode,
    )
    try:
        completion = await deps.harness.call_llm(
            llm_config,
            _synthesis_messages(
                task_input,
                tool_result=tool_result,
                source=source,
                image_parts=image_parts,
                document_parts=document_parts,
                clear_attached_files=clear_attached_files,
            ),
            response_format="json_schema",
            response_model=ResearcherSynthesisWire,
            max_tokens=researcher_completion_budget(task_input.context_packet.candidate_capabilities),
        )
        output = parse_researcher_output(completion.content)
    except BudgetExhaustedError:
        raise
    except Exception:
        logger.exception("researcher MCP synthesis failed", task_id=str(task_uuid))
        agent_metrics.record_error(deps.agent_role, "llm_stage_failure")
        return failure_output(task_uuid, summary=None, error="LLM stage failed in researcher agent")
    sources_used = output.sources_used or (source,)
    verified = map_evidence.findings if map_evidence is not None else ()
    covered_chunk_ids = map_evidence.covered_chunk_ids if map_evidence is not None else ()
    user_ask = task_input.raw_user_text or task_input.context_packet.user_text
    measured = _measure_synthesis(
        answer=output.summary,
        body=body,
        attachment_id=attachment_id,
        attachment_sources=attachment_sources,
        verified=verified,
        claims=tuple((finding.claim, finding.quote, finding.kind) for finding in output.findings),
        user_text=user_ask,
        chunks_inspected=len(covered_chunk_ids) or None,
        read_complete=_body_fully_mapped(
            body=body,
            budget_chars=budget_chars,
            covered_chunk_ids=covered_chunk_ids,
        ),
    )
    # P4: unread-chunk field search when requisite subgoals still lack findings.
    if measured is not None and body.strip():
        unread_pass = await _unread_field_search_pass(
            deps,
            task_input,
            body=body,
            budget_chars=budget_chars,
            source=source,
            task_uuid=task_uuid,
            attachment_id=attachment_id,
            attachment_sources=attachment_sources,
            measured=measured,
            covered_chunk_ids=covered_chunk_ids,
            user_ask=user_ask,
        )
        if unread_pass is not None:
            measured, extra_covered, extra_findings = unread_pass
            covered_chunk_ids = tuple(dict.fromkeys((*covered_chunk_ids, *extra_covered)))
            sources_used = (*sources_used, *(f"chunk_search:{cid}" for cid in extra_covered[:4]))
            _ = extra_findings
            logger.info(
                "researcher.unread_field_search",
                task_id=str(task_uuid),
                covered=len(covered_chunk_ids),
                findings=len(measured.findings) if measured is not None else 0,
            )
    # P0 living: paraphrase-only compare over a real body → one extractive repair pass
    # that mints verbatim map findings, then reduce again (new evidence, not Critic rewrite).
    if (
        measured is not None
        and ResearcherObservationPolicy.should_evidence_repair(
            measured_status=measured.status,
            has_source_body=bool(body.strip()),
            completed_synthesis_passes=1,
            body_fully_mapped=_body_fully_mapped(
                body=body,
                budget_chars=budget_chars,
                covered_chunk_ids=covered_chunk_ids,
            )
            if map_evidence is not None
            else False,
        )
        and can_afford_expand_repair()
    ):
        repaired = await _evidence_repair_synthesis(
            deps,
            task_input,
            body=body,
            budget_chars=budget_chars,
            source=source,
            task_uuid=task_uuid,
            attachment_id=attachment_id,
            attachment_sources=attachment_sources,
            image_parts=image_parts,
            document_parts=document_parts,
            clear_attached_files=clear_attached_files,
            llm_config=llm_config,
            fenced=fenced,
        )
        if repaired is not None:
            output, measured, evidence_excerpt = repaired
            sources_used = output.sources_used or sources_used
            logger.info(
                "researcher.evidence_repair_applied",
                task_id=str(task_uuid),
                findings=len(measured.findings) if measured is not None else 0,
            )
    # P4 N5/N9: after hops, mint honest gap finding instead of empty → FTL dump.
    # Only field/existence asks may be answered with «не найдено»: for an open content
    # ask («дай рекомендации») the synthesized summary is the answer, and claiming
    # absence would be a false negative with no proof (I7).
    if (
        measured is not None
        and not measured.findings
        and body.strip()
        and (
            ValueGroundingPolicy.classify_ask(user_ask) == "factual_fields"
            or ValueGroundingPolicy.absent_topic(user_ask) is not None
        )
        and attachment_id is not None
    ):
        gap = mint_absent_gap_finding(
            attachment_id=attachment_id,
            source_text=body,
            user_text=user_ask,
            read_complete=_body_fully_mapped(
                body=body,
                budget_chars=budget_chars,
                covered_chunk_ids=covered_chunk_ids,
            ),
        )
        if gap is not None:
            measured = _measure_synthesis(
                answer=gap.claim,
                body=body,
                attachment_id=attachment_id,
                attachment_sources=attachment_sources,
                verified=(gap,),
                claims=(),
                user_text=user_ask,
                chunks_inspected=len(covered_chunk_ids) or None,
                read_complete=_body_fully_mapped(
                    body=body,
                    budget_chars=budget_chars,
                    covered_chunk_ids=covered_chunk_ids,
                ),
            )
            if measured is not None and measured.findings:
                output = ResearcherOutput(
                    summary=gap.claim,
                    confidence=max(float(output.confidence or 0.0), 0.7),
                    sources_used=sources_used,
                    findings=(),
                    grounding_satisfied=True,
                    evidence_excerpt=evidence_excerpt,
                    evidence_attachment_id=attachment_id,
                    measured=measured,
                )
    # P4 excision (P9 C1/C3, SPEC-009): a fabricated identifier never reaches the user —
    # the span is cut and the model's prose survives. What changed is the *replacement*:
    # the old N10 path swapped the whole answer for a findings dump (or a refusal), which
    # is the deterministic overwrite C1 forbids; that branch is gone for every class.
    # The strict *findings* path (fence → measured claims) is the one gated on a trusted
    # ``extraction`` — see ``llm_research.value_grounded_fence_output``.
    if measured is not None and attachment_id is not None:
        rewritten, invented_values = ValueGroundingPolicy.excise_unfounded_values(
            answer=output.summary,
            source_text=body,
            fields=ValueGroundingPolicy.expected_fields_for_ask(user_ask),
        )
        if invented_values:
            logger.warning(
                "researcher.invented_answer_value",
                task_id=str(task_uuid),
                values=len(invented_values),
                extraction=TaskClassPolicy.is_strict_extraction(
                    task_input.task_class, task_input.task_class_confidence
                ),
            )
            output = output.model_copy(update={"summary": rewritten})
            if not rewritten.strip():
                # Nothing but invented values: the honest empty answer, not a dump.
                measured = WorkerResult(
                    status="no_evidence",
                    findings=(),
                    missing=(MISSING_QUOTES_NOT_VERBATIM,),
                    coverage=measured.coverage,
                )
    # G12/G14: a contact value the tool payload does not contain is invented, whatever
    # its shape. Only the value span (with its label) is cut; prose the model wrote
    # around it stays, and the boundary's disclosure gate owns the «was it asked?» rule.
    invented_contacts = ContactDisclosurePolicy.ungrounded_values(
        answer=output.summary,
        source_text=body,
    )
    if invented_contacts:
        stripped = ContactDisclosurePolicy.drop_values(output.summary, invented_contacts)
        logger.warning(
            "researcher.invented_contact_value",
            task_id=str(task_uuid),
            values=len(invented_contacts),
        )
        if stripped.strip():
            output = output.model_copy(update={"summary": stripped})
    output = ResearcherOutput(
        summary=(
            output.summary
            if ContactDisclosurePolicy.asks_for_contacts(user_ask)
            else ContactDisclosurePolicy.sanitize_text(output.summary)
        ),
        confidence=output.confidence,
        sources_used=sources_used,
        findings=output.findings,
        grounding_satisfied=True,
        grounding_degraded=False,
        cannot_answer_without_source=False,
        evidence_excerpt=evidence_excerpt,
        evidence_attachment_id=attachment_id,
        measured=measured,
        # A downgraded (no_evidence) answer is not a delivered read: the label belongs to
        # the tool payload that actually backs prose, not to the call itself.
        tool_evidence=(f"{server_name}.{tool_name}",) if output.summary.strip() else (),
    )
    agent_metrics.record_grounding_satisfied()
    status: Literal["success", "failure", "partial"] = (
        "partial" if output.confidence < deps.config.confidence_threshold else "success"
    )
    return AgentOutput(
        task_id=task_uuid,
        status=status,
        confidence=output.confidence,
        output=output,
    )


def _measure_synthesis(
    *,
    answer: str,
    body: str,
    attachment_id: UUID | None,
    attachment_sources: tuple[tuple[UUID, str], ...],
    verified: tuple[Finding, ...],
    claims: tuple[tuple[str, str, str], ...],
    user_text: str = "",
    chunks_inspected: int | None = None,
    expected_fields: tuple[str, ...] | None = None,
    read_complete: bool | None = None,
) -> WorkerResult | None:
    """Build measured WorkerResult for singular or plural attachment sources."""
    fields = expected_fields
    if fields is None and ValueGroundingPolicy.classify_ask(user_text) == "factual_fields":
        fields = ValueGroundingPolicy.expected_fields_for_ask(user_text)
    if attachment_sources:
        return worker_result_from_multi_sources(
            answer=answer,
            sources=attachment_sources,
            verified=verified,
            claims=claims,
            user_text=user_text,
            expected_fields=fields,
            chunks_inspected=chunks_inspected,
            read_complete=read_complete,
        )
    if attachment_id is not None and body.strip():
        return worker_result_from_sources(
            answer=answer,
            attachment_id=attachment_id,
            source_text=body,
            verified=verified,
            claims=claims,
            user_text=user_text,
            expected_fields=fields,
            chunks_inspected=chunks_inspected,
            read_complete=read_complete,
        )
    return None


def _body_fully_mapped(
    *,
    body: str,
    budget_chars: int,
    covered_chunk_ids: tuple[str, ...],
) -> bool:
    """True when the first map pass already read every planned slice of the body.

    A forced repair map over the same slices cannot mint new evidence (SPEC-001 §6),
    so the caller must skip it instead of paying for a duplicate LLM pass.
    """
    if not covered_chunk_ids:
        return False
    planned = DocumentSynthesisPolicy.plan(
        body,
        budget_chars=budget_chars,
        max_chunks=CHUNKED_SYNTHESIS_MAX_CHUNKS,
    )
    covered = frozenset(covered_chunk_ids)
    return bool(planned) and all(f"chunk:{chunk.index}" in covered for chunk in planned)


async def _evidence_repair_synthesis(
    deps: McpPathDeps,
    task_input: ResearcherInput,
    *,
    body: str,
    budget_chars: int,
    source: str,
    task_uuid: UUID,
    attachment_id: UUID | None,
    attachment_sources: tuple[tuple[UUID, str], ...],
    image_parts: tuple[ImagePart, ...],
    document_parts: tuple[DocumentPart, ...],
    clear_attached_files: bool,
    llm_config: object,
    fenced: str,
) -> tuple[ResearcherOutput, WorkerResult, str] | None:
    """Force extractive map notes, then one reduce — acquires quotes for I3 (P0)."""
    map_evidence = await _map_evidence_notes(
        deps,
        task_input,
        body,
        budget_chars=budget_chars,
        source=source,
        task_uuid=task_uuid,
        attachment_id=attachment_id,
        attachment_sources=attachment_sources,
        force=True,
    )
    if map_evidence is None or not map_evidence.findings:
        logger.info("researcher.evidence_repair_no_map_findings", task_id=str(task_uuid))
        return None
    notes = map_evidence.notes
    evidence_excerpt = (notes or fenced)[:EVIDENCE_EXCERPT_MAX_CHARS]
    tool_result = wrap_untrusted_tool_output(notes, source=f"{source}:notes:repair")
    try:
        completion = await deps.harness.call_llm(
            llm_config,  # type: ignore[arg-type]
            _synthesis_messages(
                task_input,
                tool_result=tool_result,
                source=source,
                image_parts=image_parts,
                document_parts=document_parts,
                clear_attached_files=clear_attached_files,
            ),
            response_format="json_schema",
            response_model=ResearcherSynthesisWire,
            max_tokens=researcher_completion_budget(task_input.context_packet.candidate_capabilities),
        )
        output = parse_researcher_output(completion.content)
    except BudgetExhaustedError:
        raise
    except Exception:
        logger.warning("researcher.evidence_repair_llm_failed", task_id=str(task_uuid), exc_info=True)
        return None
    repair_ask = task_input.raw_user_text or task_input.context_packet.user_text
    measured = _measure_synthesis(
        answer=output.summary,
        body=body,
        attachment_id=attachment_id,
        attachment_sources=attachment_sources,
        verified=map_evidence.findings,
        claims=tuple((finding.claim, finding.quote, finding.kind) for finding in output.findings),
        user_text=repair_ask,
        chunks_inspected=len(map_evidence.covered_chunk_ids) or None,
        read_complete=_body_fully_mapped(
            body=body,
            budget_chars=budget_chars,
            covered_chunk_ids=map_evidence.covered_chunk_ids,
        ),
    )
    if measured is None or measured.status == "no_evidence":
        # Map minted verified findings — answer from those claims alone (extractive).
        if map_evidence.findings:
            summary_lines = [f.claim for f in map_evidence.findings[:EVIDENCE_MAX_FINDINGS]]
            summary = "\n".join(summary_lines) if summary_lines else output.summary
            measured = _measure_synthesis(
                answer=summary,
                body=body,
                attachment_id=attachment_id,
                attachment_sources=attachment_sources,
                verified=map_evidence.findings,
                claims=(),
                user_text=repair_ask,
                chunks_inspected=len(map_evidence.covered_chunk_ids) or None,
                read_complete=_body_fully_mapped(
                    body=body,
                    budget_chars=budget_chars,
                    covered_chunk_ids=map_evidence.covered_chunk_ids,
                ),
            )
            if measured is not None and measured.findings:
                output = ResearcherOutput(
                    summary=summary,
                    confidence=max(float(output.confidence or 0.0), 0.7),
                    sources_used=output.sources_used or (source,),
                    findings=(),
                    grounding_satisfied=True,
                    evidence_excerpt=evidence_excerpt,
                    evidence_attachment_id=attachment_id,
                    measured=measured,
                )
                return output, measured, evidence_excerpt
        return None
    output = ResearcherOutput(
        summary=output.summary,
        confidence=output.confidence,
        sources_used=output.sources_used or (source,),
        findings=output.findings,
        grounding_satisfied=True,
        evidence_excerpt=evidence_excerpt,
        evidence_attachment_id=attachment_id,
        measured=measured,
    )
    return output, measured, evidence_excerpt


def _verbatim_requested(task_input: ResearcherInput) -> bool:
    """Shared seal SoT (capability ∩ response_shape) — same as fence reason_only."""
    from palatium_ai.domain.policies.file_reference import FileReferencePolicy

    return FileReferencePolicy.seals_thread_file_body(
        candidate_capabilities=task_input.context_packet.candidate_capabilities,
        response_shape=task_input.context_packet.response_shape,
    )


def _verbatim_mcp_output(
    raw: str,
    *,
    source: str,
    task_uuid: UUID,
    confidence_threshold: float,
    attachment_id: UUID | None = None,
    user_text: str = "",
) -> AgentOutput:
    """Keep the tool body. The envelope stays out of the user-visible summary."""
    body = strip_untrusted_tool_output(raw).strip()
    if not body:
        logger.warning(
            "researcher.mcp_empty_result",
            tool=source,
            task_id=str(task_uuid),
        )
        return soft_empty_output(task_uuid, error=MCP_EMPTY_RESULT)
    # P4: factual asks over a sealed attachment → value findings, not a raw dump.
    if attachment_id is not None and ValueGroundingPolicy.classify_ask(user_text) == "factual_fields":
        measured = worker_result_from_sources(
            answer=user_text,
            attachment_id=attachment_id,
            source_text=body,
            user_text=user_text,
            expected_fields=ValueGroundingPolicy.expected_fields_for_ask(user_text),
            chunks_inspected=1,
            # The tool body is the whole reply for this attachment; a truncation marker
            # inside it still downgrades the scope to ``partial_read``.
            read_complete=True,
        )
        if measured.findings:
            summary = "\n".join(finding.claim for finding in measured.findings)
            confidence = max(confidence_threshold, 0.85)
            output = ResearcherOutput(
                summary=summary[:SUMMARY_MAX_CHARS],
                confidence=confidence,
                sources_used=(source, "value_grounding"),
                grounding_satisfied=True,
                evidence_excerpt=body[:EVIDENCE_EXCERPT_MAX_CHARS],
                evidence_attachment_id=attachment_id,
                measured=measured,
                tool_evidence=(source.removeprefix("mcp:"),),
            )
            agent_metrics.record_grounding_satisfied()
            return AgentOutput(
                task_id=task_uuid,
                status="partial" if measured.status == "partial" else "success",
                confidence=confidence,
                output=output,
            )
    if len(body) > SUMMARY_MAX_CHARS:
        body = body[:SUMMARY_MAX_CHARS].rstrip() + "…"
    # Sealed attachment body is evidence, not a thin MCP stub — don't partial-gate
    # short files into Critic/Formatter rewrite (W10.2 att_unique).
    scored = score_mcp_tool_confidence(is_error=False, summary_chars=len(body))
    confidence = max(confidence_threshold, scored) if source.endswith(f".{_READ_ATTACHMENT_TOOL}") else scored
    output = ResearcherOutput(
        summary=body,
        confidence=confidence,
        sources_used=(source,),
        grounding_satisfied=True,
        evidence_excerpt=body,
        evidence_attachment_id=attachment_id,
        tool_evidence=(source.removeprefix("mcp:"),),
    )
    agent_metrics.record_grounding_satisfied()
    status: Literal["success", "failure", "partial"] = "partial" if confidence < confidence_threshold else "success"
    return AgentOutput(
        task_id=task_uuid,
        status=status,
        confidence=confidence,
        output=output,
    )


@dataclass(frozen=True)
class MapEvidence:
    """Map-step output: notes for the reduce call plus the quotes that survived verification.

    A chunked read hands the reduce step *notes*, never the document. If the reduce step were the
    only source of findings, a quote would be checked against those notes — i.e. against a
    paraphrase — and a fabricated citation would pass. So evidence is minted here, where the model
    saw ``body[chunk.start:chunk.end]``, and checked against exactly that slice (I3).
    """

    notes: str
    findings: tuple[Finding, ...] = ()
    covered_chunk_ids: tuple[str, ...] = ()


async def _map_evidence_notes(  # noqa: C901 — map loop + P4 unread preference
    deps: McpPathDeps,
    task_input: ResearcherInput,
    body: str,
    *,
    budget_chars: int,
    source: str,
    task_uuid: UUID,
    attachment_id: UUID | None = None,
    attachment_sources: tuple[tuple[UUID, str], ...] = (),
    force: bool = False,
    prefer_pending_fields: tuple[str, ...] = (),
    already_covered: frozenset[str] = frozenset(),
    chunk_limit: int | None = None,
) -> MapEvidence | None:
    """Read a document longer than one prompt in bounded slices (map step).

    ``None`` means "not sharded": the caller keeps the single-pass prompt, so a map
    failure degrades to the previous behaviour instead of failing the turn (035).

    ``force=True`` (evidence repair): always map at least one chunk so verbatim
    findings can be minted even when the body fits a single synthesis prompt.

    P4: when ``prefer_pending_fields`` is set, unread keyword-relevant chunks are mapped first.
    """
    needs = DocumentSynthesisPolicy.needs_chunking(body_chars=len(body), budget_chars=budget_chars)
    if not needs and not force and not prefer_pending_fields:
        return None
    if not body.strip():
        return None
    planned = DocumentSynthesisPolicy.plan(
        body,
        budget_chars=budget_chars,
        max_chunks=CHUNKED_SYNTHESIS_MAX_CHUNKS,
    )
    if prefer_pending_fields:
        selected = ValueGroundingPolicy.select_unread_chunks(
            planned,
            body=body,
            covered=already_covered,
            pending=prefer_pending_fields,
            limit=chunk_limit or min(3, CHUNKED_SYNTHESIS_MAX_CHUNKS),
        )
        chunks = selected or planned
    else:
        chunks = planned
    llm_config = researcher_llm_config(
        deps.config,
        strategy=task_input.context_packet.execution_plan.strategy,
        composer_mode=task_input.context_packet.composer_mode,
    )
    notes: list[str] = []
    findings: list[Finding] = []
    covered: list[str] = []
    for chunk in chunks:
        cid = f"chunk:{getattr(chunk, 'index', 0)}"
        if cid in already_covered and prefer_pending_fields:
            continue
        payload = json.dumps(
            {
                "user_ask": task_input.context_packet.user_text,
                "response_shape": task_input.context_packet.response_shape,
                "part": f"{chunk.index + 1}/{len(planned)}",
                "content": body[chunk.start : chunk.end],
            },
            ensure_ascii=False,
        )
        messages = [
            ChatMessage(role="system", content=RESEARCHER_CHUNK_MAP_PROMPT),
            ChatMessage(role="user", content=payload),
        ]
        try:
            completion = await deps.harness.call_llm(
                llm_config,
                messages,
                max_tokens=CHUNK_NOTE_MAX_TOKENS,
            )
        except BudgetExhaustedError:
            # SPEC-007: a chunk note is optional, but the budget is not — swallowing the stop
            # here would let the remaining chunks keep spending a spent allowance.
            raise
        except Exception:
            logger.exception(
                "researcher.chunk_map_failed",
                task_id=str(task_uuid),
                part=chunk.index + 1,
                source=source,
            )
            return None
        covered.append(cid)
        note = completion.content.strip()
        if note:
            notes.append(f"[part {chunk.index + 1}/{len(planned)}]\n{note}")
            slice_text = body[chunk.start : chunk.end]
            if len(findings) < EVIDENCE_MAX_FINDINGS:
                findings.extend(
                    _map_findings_for_slice(
                        note,
                        slice_text=slice_text,
                        attachment_id=attachment_id,
                        attachment_sources=attachment_sources,
                    )
                )
            # P4: also mint value findings from the unread slice itself (table cells).
            if attachment_id is not None and prefer_pending_fields:
                from palatium_ai.application.services.evidence_measure import merge_value_grounded_findings

                findings.extend(
                    merge_value_grounded_findings(
                        answer=note,
                        attachment_id=attachment_id,
                        source_text=slice_text,
                        base=(),
                        user_text=task_input.context_packet.user_text,
                        expected_fields=prefer_pending_fields,
                    )
                )
    if not notes and not covered:
        return None
    agent_metrics.record_transform(kind="chunked_synthesis")
    logger.info(
        "researcher.chunked_synthesis",
        task_id=str(task_uuid),
        parts=len(chunks),
        body_chars=len(body),
        source=source,
        findings=min(len(findings), EVIDENCE_MAX_FINDINGS),
        force=force,
        covered=len(covered),
    )
    return MapEvidence(
        notes="\n\n".join(notes) if notes else "(unread field search — no new notes)",
        findings=tuple(findings[:EVIDENCE_MAX_FINDINGS]),
        covered_chunk_ids=tuple(covered),
    )


async def _unread_field_search_pass(
    deps: McpPathDeps,
    task_input: ResearcherInput,
    *,
    body: str,
    budget_chars: int,
    source: str,
    task_uuid: UUID,
    attachment_id: UUID | None,
    attachment_sources: tuple[tuple[UUID, str], ...],
    measured: WorkerResult,
    covered_chunk_ids: tuple[str, ...],
    user_ask: str,
) -> tuple[WorkerResult, tuple[str, ...], tuple[Finding, ...]] | None:
    """P4: map unread keyword chunks while requisite fields remain open."""
    ask_class = ValueGroundingPolicy.classify_ask(user_ask)
    if ask_class != "factual_fields":
        return None
    findings = measured.findings
    expected = ValueGroundingPolicy.expected_fields_for_ask(user_ask)
    pending = ValueGroundingPolicy.pending_fields(expected=expected, findings=findings)
    planned = DocumentSynthesisPolicy.plan(
        body,
        budget_chars=budget_chars,
        max_chunks=CHUNKED_SYNTHESIS_MAX_CHUNKS,
    )
    covered = frozenset(covered_chunk_ids)
    unread = ValueGroundingPolicy.select_unread_chunks(
        planned,
        body=body,
        covered=covered,
        pending=pending,
        limit=3,
    )
    hop_ceiling = _max_tool_hops_for(task_input)
    if not ResearcherObservationPolicy.should_unread_field_search(
        factual_ask=True,
        pending_fields=pending,
        unread_chunks_remain=bool(unread),
        completed_hops=max(1, len(covered_chunk_ids)),
        max_tool_hops=hop_ceiling,
    ):
        return None
    # Deterministic value mint over the full body first (covers table cells without another LLM hop).
    if attachment_id is not None:
        answer_seed = "\n".join(f.claim for f in findings) if findings else user_ask
        remasured = _measure_synthesis(
            answer=answer_seed,
            body=body,
            attachment_id=attachment_id,
            attachment_sources=attachment_sources,
            verified=findings,
            claims=(),
            user_text=user_ask,
            chunks_inspected=len(covered) or len(planned),
            read_complete=len(covered) >= len(planned),
            expected_fields=expected,
        )
        if remasured is not None and remasured.findings:
            still_pending = ValueGroundingPolicy.pending_fields(
                expected=expected,
                findings=remasured.findings,
            )
            if not still_pending:
                return remasured, tuple(f"chunk:{c.index}" for c in planned), remasured.findings
            measured = remasured
            findings = remasured.findings
            pending = still_pending
    # Bounded LLM map over remaining unread slices.
    mapped = await _map_evidence_notes(
        deps,
        task_input,
        body,
        budget_chars=budget_chars,
        source=source,
        task_uuid=task_uuid,
        attachment_id=attachment_id,
        attachment_sources=attachment_sources,
        force=True,
        prefer_pending_fields=pending,
        already_covered=covered,
        chunk_limit=3,
    )
    if mapped is None:
        return (measured, (), findings) if findings else None
    remasured = _measure_synthesis(
        answer="\n".join([*(f.claim for f in findings), *(f.claim for f in mapped.findings)]) or user_ask,
        body=body,
        attachment_id=attachment_id,
        attachment_sources=attachment_sources,
        verified=(*findings, *mapped.findings),
        claims=(),
        user_text=user_ask,
        chunks_inspected=len(covered) + len(mapped.covered_chunk_ids),
        read_complete=len(covered) + len(mapped.covered_chunk_ids) >= len(planned),
        expected_fields=expected,
    )
    if remasured is None:
        return None
    return remasured, mapped.covered_chunk_ids, mapped.findings


def _map_findings_for_slice(
    note: str,
    *,
    slice_text: str,
    attachment_id: UUID | None,
    attachment_sources: tuple[tuple[UUID, str], ...],
) -> list[Finding]:
    """Mint map findings attributed to the correct attachment (singular or plural)."""
    if attachment_sources:
        out: list[Finding] = []
        for aid, text in attachment_sources:
            if not text.strip():
                continue
            out.extend(findings_from_answer(note, attachment_id=aid, source_text=text))
            if len(out) >= EVIDENCE_MAX_FINDINGS:
                break
        return out[:EVIDENCE_MAX_FINDINGS]
    if attachment_id is None:
        return []
    return list(
        findings_from_answer(
            note,
            attachment_id=attachment_id,
            source_text=slice_text,
        )
    )


def _synthesis_messages(
    task_input: ResearcherInput,
    *,
    tool_result: str,
    source: str,
    image_parts: tuple[ImagePart, ...] = (),
    document_parts: tuple[DocumentPart, ...] = (),
    clear_attached_files: bool = False,
) -> list[ChatMessage]:
    """Same researcher JSON contract as the dialog path; evidence is the MCP payload."""
    memory_hints = list(task_input.memory_hints[:4])
    # История — живыми репликами (SPEC-003 §5); бюджет по целым репликам (I5).
    dialog_messages = (
        limit_history_messages(history_messages(task_input.dialog_window), max_chars=6_000)
        if task_input.dialog_window is not None
        else ()
    )
    attached = "" if clear_attached_files else task_input.context_packet.untrusted_context
    payload: dict[str, object] = {
        "user_text": task_input.context_packet.user_text,
        "task_kind": task_input.context_packet.task_kind,
        "response_shape": task_input.context_packet.response_shape,
        "requires_mcp": task_input.context_packet.requires_mcp,
        "candidate_capabilities": list(task_input.context_packet.candidate_capabilities),
        "route_plan": task_input.context_packet.route_plan,
        "context_summary": task_input.context_packet.context_summary,
        # attached_files → role=tool via tool_contents (I4); mcp result is already fenced.
        "previous_answer": task_input.prior_context,
        "revision_feedback": task_input.revision_feedback,
        "user_facts": memory_hints,
        "mcp_tool_result": tool_result,
        "mcp_source": source,
    }
    # Code-owned labels for multi-hit search — never invent an id; ask a closed choice.
    stripped = strip_untrusted_tool_output(tool_result)
    if source.endswith((".search_employees", ".list_department_employees")):
        labels = ResearcherObservationPolicy.employee_hit_labels(stripped)
        if len(labels) >= 2:
            payload["employee_choice_labels"] = list(labels)
    if source.endswith(".search_documents"):
        doc_labels = ResearcherObservationPolicy.document_hit_labels(stripped)
        if len(doc_labels) >= 2:
            payload["document_choice_labels"] = list(doc_labels)
    memory_block = "\n".join(f"- {hint}" for hint in memory_hints if str(hint).strip())
    tool_contents: tuple[str, ...] = ()
    if not clear_attached_files and attached.strip():
        tool_contents = (wrap_untrusted_tool_output(attached, source="attached_files"),)
    system = RESEARCHER_SYSTEM_PROMPT
    if str(task_input.context_packet.answer_source).strip() == "edms_corpus":
        system = f"{system}\n{RESEARCHER_EDMS_SYSTEM_NOTE}"
    assembled = PromptAssemblyPolicy.assemble(
        PromptAssemblyParts(
            system_identity=system,
            memory_block=memory_block,
            tool_contents=tool_contents,
            dialog_messages=dialog_messages,
            user_content=json.dumps(payload, ensure_ascii=False),
            image_parts=image_parts,
            document_parts=() if clear_attached_files else document_parts,
        )
    )
    return list(assembled.messages)
