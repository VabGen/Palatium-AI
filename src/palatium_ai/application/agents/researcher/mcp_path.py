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
    RESEARCHER_SYSTEM_PROMPT,
)
from palatium_ai.application.agents.researcher.schema import ResearcherSynthesisWire
from palatium_ai.application.services.evidence_measure import (
    EVIDENCE_MAX_FINDINGS,
    findings_from_answer,
    worker_result_from_sources,
)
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
from palatium_ai.domain.agents.evidence import Finding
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
from palatium_ai.domain.llm.models import ChatMessage, DocumentPart, ImagePart
from palatium_ai.domain.mcp.models import MCPToolDescriptor
from palatium_ai.domain.mcp.tool_policy import (
    classify_risk_tier,
    classify_side_effect,
    requires_interrupt_before_call,
    resolve_platform_pin,
)
from palatium_ai.domain.memory.tool_output import strip_untrusted_tool_output, wrap_untrusted_tool_output
from palatium_ai.domain.policies.document_synthesis import DocumentSynthesisPolicy
from palatium_ai.domain.policies.file_reference import FileReferencePolicy
from palatium_ai.domain.policies.hop_budget import HopBudgetPolicy
from palatium_ai.domain.policies.prompt_assembly import PromptAssemblyParts, PromptAssemblyPolicy
from palatium_ai.domain.policies.researcher_observation import ResearcherObservationPolicy
from palatium_ai.domain.policies.retrieval import RetrievalPolicy
from palatium_ai.domain.policies.turn_budget import BudgetExhaustedError

if TYPE_CHECKING:
    from palatium_ai.application.services.attachment_reference_resolver import (
        AttachmentReferenceResolver,
    )
    from palatium_ai.application.services.mcp_capabilities import MCPCapabilityIndex
    from palatium_ai.domain.agents.agent_config import AgentConfig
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
    ids = resolution.attachment_ids[:_MAX_PLURAL_READ_FILES]
    if len(ids) < 2:
        if resolution.status != "resolved":
            logger.info(
                "researcher.plural_read_unresolved",
                status=resolution.status,
                reason=resolution.reason,
                task_id=task_input.task_id,
            )
        return None
    if len(resolution.attachment_ids) > len(ids):
        # Silent truncation would answer about "all files" while skipping some (040).
        logger.warning(
            "researcher.plural_read_capped",
            resolved_count=len(resolution.attachment_ids),
            read_count=len(ids),
            task_id=task_input.task_id,
        )
    logger.info(
        "researcher.plural_read_resolved",
        reason=resolution.reason,
        file_count=len(ids),
        task_id=task_input.task_id,
    )
    return ids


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
) -> AgentOutput:
    """Read N thread files, then synthesize once over the merged fences.

    The per-file character budget is one document budget *divided* among the files:
    the synthesis prompt contracts exactly one attachment payload (065), so N full
    documents would silently truncate the last one. Each read reports ``truncated``
    itself, which keeps the loss visible to the model instead of silent.
    """
    user_id = (context.user_id or "").strip()
    per_file_chars = max(1, READ_ATTACHMENT_OUTPUT_MAX_CHARS // len(attachment_ids))
    outcomes: list[MCPToolCallOutcome] = []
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
    if not outcomes:
        return failure_output(task_uuid, summary=None, error=MCP_TOOL_ERROR)
    merged = merge_attachment_read_outcomes(tuple(outcomes))
    return await mcp_outcome_to_output(
        deps,
        task_input,
        merged,
        server_name,
        tool_name,
        task_uuid,
        image_parts=image_parts,
        document_parts=document_parts,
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
    """
    mcp_registry = deps.mcp_registry
    descriptor = await fetch_mcp_descriptor(deps, mcp_registry, _PLATFORM_SERVER, _READ_ATTACHMENT_TOOL, task_input.task_id)
    if descriptor is None:
        return None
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

    binding = await resolve_mcp_tool_binding(deps, task_input)
    if binding is None:
        if deps.capability_index.degraded_servers() and task_input.context_packet.requires_mcp:
            # The turn cannot be answered without external data, and the module that
            # would supply it is down: say so instead of answering from the model alone
            # (Level 5 graceful degradation, 055).
            logger.warning(
                "researcher.mcp_degraded_no_binding",
                task_id=task_input.task_id,
                degraded_servers=list(deps.capability_index.degraded_servers()),
            )
            agent_metrics.record_error(deps.agent_role, "mcp_server_unavailable")
            return failure_output(task_uuid, summary=None, error=MCP_SERVER_UNAVAILABLE)
        return None
    server_name, tool_name = binding

    descriptor = await fetch_mcp_descriptor(deps, mcp_registry, server_name, tool_name, task_input.task_id)
    if descriptor is None:
        return None

    # Explicit "every file of this dialog" ask → one read per file, one synthesis over
    # the combined evidence. Resolved here, not by the model: plurality is Intent's
    # axis, identity stays a policy decision (055, 070).
    plural_ids: tuple[UUID, ...] | None = None
    if (server_name, tool_name) == (_PLATFORM_SERVER, _READ_ATTACHMENT_TOOL):
        plural_ids = await _plural_read_ids(deps, task_input, context)
    if plural_ids is not None:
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
    # Bounded observation loop (max 2 hops): truncated fence/tool body → JIT re-read.
    raw_probe = mcp_joined_text(outcome_or_failure)
    if not ResearcherObservationPolicy.needs_tool_reread(
        attached_files=task_input.context_packet.untrusted_context,
        tool_result=raw_probe,
        completed_hops=1,
    ):
        return first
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


async def resolve_mcp_tool_binding(
    deps: McpPathDeps,
    task_input: object,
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
    try:
        return await deps.argument_builder.build_arguments(
            descriptor=descriptor,
            user_text=task_input.context_packet.user_text,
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
            )
        outcome = MCPToolCallOutcome(content=[{"type": "text", "text": body}])
    if _verbatim_requested(task_input):
        return _verbatim_mcp_output(
            raw,
            source=source,
            task_uuid=task_uuid,
            confidence_threshold=deps.config.confidence_threshold,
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


async def synthesize_mcp_output(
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
) -> AgentOutput:
    """Second agent-loop step: the tool body stays in the prompt, the model writes summary.

    ``attachment_id`` is reader metadata lifted from the ``read_attachment`` envelope before it was
    merged into a fence. Without it the answer's ``findings`` could not be checked against the file
    (I1/I3) — and with it the check is arithmetic, not trust.
    """
    body = mcp_joined_text(outcome)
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
    sources = output.sources_used or (source,)
    output = ResearcherOutput(
        summary=output.summary,
        confidence=output.confidence,
        sources_used=sources,
        findings=output.findings,
        grounding_satisfied=True,
        grounding_degraded=False,
        cannot_answer_without_source=False,
        evidence_excerpt=evidence_excerpt,
        evidence_attachment_id=attachment_id,
        # Measured here and not in the bridge: ``body`` is the whole attachment text, while the
        # excerpt handed downstream is bounded (or, when chunked, replaced by notes). Checking a
        # quote against a paraphrase of the document would make I3 decorative.
        measured=(
            worker_result_from_sources(
                answer=output.summary,
                attachment_id=attachment_id,
                source_text=body,
                verified=(map_evidence.findings if map_evidence is not None else ()),
                claims=((finding.claim, finding.quote) for finding in output.findings),
            )
            if attachment_id is not None and body.strip()
            else None
        ),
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


async def _map_evidence_notes(
    deps: McpPathDeps,
    task_input: ResearcherInput,
    body: str,
    *,
    budget_chars: int,
    source: str,
    task_uuid: UUID,
    attachment_id: UUID | None = None,
) -> MapEvidence | None:
    """Read a document longer than one prompt in bounded slices (map step).

    ``None`` means "not sharded": the caller keeps the single-pass prompt, so a map
    failure degrades to the previous behaviour instead of failing the turn (035).
    """
    if not DocumentSynthesisPolicy.needs_chunking(body_chars=len(body), budget_chars=budget_chars):
        return None
    chunks = DocumentSynthesisPolicy.plan(
        body,
        budget_chars=budget_chars,
        max_chunks=CHUNKED_SYNTHESIS_MAX_CHUNKS,
    )
    llm_config = researcher_llm_config(
        deps.config,
        strategy=task_input.context_packet.execution_plan.strategy,
        composer_mode=task_input.context_packet.composer_mode,
    )
    notes: list[str] = []
    findings: list[Finding] = []
    for chunk in chunks:
        payload = json.dumps(
            {
                "user_ask": task_input.context_packet.user_text,
                "response_shape": task_input.context_packet.response_shape,
                "part": f"{chunk.index + 1}/{len(chunks)}",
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
        note = completion.content.strip()
        if note:
            notes.append(f"[part {chunk.index + 1}/{len(chunks)}]\n{note}")
            if attachment_id is not None and len(findings) < EVIDENCE_MAX_FINDINGS:
                # The map model read this slice and nothing else, so this slice is the text its
                # quotes must be found in — checking against the whole body would accept a quote
                # from a part the model never saw.
                findings.extend(
                    findings_from_answer(
                        note,
                        attachment_id=attachment_id,
                        source_text=body[chunk.start : chunk.end],
                    )
                )
    if not notes:
        return None
    agent_metrics.record_transform(kind="chunked_synthesis")
    logger.info(
        "researcher.chunked_synthesis",
        task_id=str(task_uuid),
        parts=len(chunks),
        body_chars=len(body),
        source=source,
        findings=min(len(findings), EVIDENCE_MAX_FINDINGS),
    )
    return MapEvidence(
        notes="\n\n".join(notes),
        findings=tuple(findings[:EVIDENCE_MAX_FINDINGS]),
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
    payload = {
        "user_text": task_input.context_packet.user_text,
        "task_kind": task_input.context_packet.task_kind,
        "requires_mcp": task_input.context_packet.requires_mcp,
        "candidate_capabilities": list(task_input.context_packet.candidate_capabilities),
        "route_plan": task_input.context_packet.route_plan,
        "context_summary": task_input.context_packet.context_summary,
        "attached_files": attached,
        "previous_answer": task_input.prior_context,
        "revision_feedback": task_input.revision_feedback,
        "user_facts": memory_hints,
        "mcp_tool_result": tool_result,
        "mcp_source": source,
    }
    memory_block = "\n".join(f"- {hint}" for hint in memory_hints if str(hint).strip())
    assembled = PromptAssemblyPolicy.assemble(
        PromptAssemblyParts(
            system_identity=RESEARCHER_SYSTEM_PROMPT,
            memory_block=memory_block,
            dialog_messages=dialog_messages,
            user_content=json.dumps(payload, ensure_ascii=False),
            image_parts=image_parts,
            document_parts=() if clear_attached_files else document_parts,
        )
    )
    return list(assembled.messages)
