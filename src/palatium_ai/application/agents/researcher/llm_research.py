# src/palatium_ai/application/agents/researcher/llm_research.py

"""LLM research path (no MCP tool call) for ResearcherAgent."""

from __future__ import annotations

import json

from typing import TYPE_CHECKING, Literal
from uuid import UUID

from palatium_ai.application.agents.researcher.config import (
    SUMMARY_MAX_CHARS,
    researcher_completion_budget,
    researcher_llm_config,
)
from palatium_ai.application.agents.researcher.expand_repair import (
    apply_expand_gate,
    expand_requested,
    file_body_from_fence,
)
from palatium_ai.application.agents.researcher.outcomes import failure_output
from palatium_ai.application.agents.researcher.parsing import (
    parse_researcher_output,
    score_mcp_tool_confidence,
    unwrap_read_attachment_text,
)
from palatium_ai.application.agents.researcher.prompts import (
    RESEARCHER_EDMS_SYSTEM_NOTE,
    RESEARCHER_EDMS_UNAVAILABLE_SYSTEM_NOTE,
    RESEARCHER_EXPAND_SYSTEM_NOTE,
    RESEARCHER_SYSTEM_PROMPT,
    RESEARCHER_UNGROUNDED_SYSTEM_NOTE,
)
from palatium_ai.application.agents.researcher.schema import ResearcherSynthesisWire
from palatium_ai.application.agents.skill_hydrate import hydrate_skill_references
from palatium_ai.application.services.evidence_measure import (
    mint_absent_gap_finding,
    worker_result_from_sources,
)
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.contracts import AgentContext
from palatium_ai.domain.agents.messages import AgentOutput
from palatium_ai.domain.agents.researcher import ResearcherInput, ResearcherOutput
from palatium_ai.domain.attachments.citations import attachment_ids_from_untrusted_context
from palatium_ai.domain.content.page_markers import strip_page_markers
from palatium_ai.domain.dialog.history import history_messages, limit_history_messages
from palatium_ai.domain.llm.models import ChatMessage, DocumentPart, ImagePart
from palatium_ai.domain.memory.tool_output import wrap_untrusted_tool_output
from palatium_ai.domain.policies.expand_answer import ExpandAnswerPolicy
from palatium_ai.domain.policies.file_reference import FileReferencePolicy
from palatium_ai.domain.policies.locale import ReplyLocalePolicy
from palatium_ai.domain.policies.prompt_assembly import PromptAssemblyParts, PromptAssemblyPolicy
from palatium_ai.domain.policies.researcher_observation import ResearcherObservationPolicy
from palatium_ai.domain.policies.turn_budget import BudgetExhaustedError
from palatium_ai.domain.policies.value_grounding import (
    DEFAULT_REQUISITE_FIELDS,
    ValueGroundingPolicy,
)

if TYPE_CHECKING:
    from palatium_ai.application.tools.executor import ToolExecutor
    from palatium_ai.domain.agents.agent_config import AgentConfig
    from palatium_ai.domain.ports.harness import HarnessPort
    from palatium_ai.domain.ports.mcp import MCPRegistryPort, McpToolCallRecorderPort

logger = get_logger(__name__)


def _expand_ask(task_input: ResearcherInput) -> str:
    """Topic deepen uses the spoken ask; rewrite stays for retrieval on the packet."""
    return (task_input.raw_user_text or task_input.context_packet.user_text or "").strip()


def _researcher_system_prompt(
    *,
    grounding_degraded: bool,
    wants_expand: bool,
    fence_body: str,
    answer_source: str = "",
) -> str:
    system = RESEARCHER_SYSTEM_PROMPT
    edms_world = (answer_source or "").strip() == "edms_corpus"
    if grounding_degraded and edms_world:
        system = f"{system}\n{RESEARCHER_EDMS_UNAVAILABLE_SYSTEM_NOTE}"
    elif grounding_degraded:
        system = f"{system}\n{RESEARCHER_UNGROUNDED_SYSTEM_NOTE}"
    elif edms_world:
        system = f"{system}\n{RESEARCHER_EDMS_SYSTEM_NOTE}"
    if wants_expand and fence_body:
        system = f"{system}\n{RESEARCHER_EXPAND_SYSTEM_NOTE}"
    return system


def _fold_revision_into_messages(
    messages: list[ChatMessage],
    extra_revision: str | None,
) -> list[ChatMessage]:
    """Fold expand-repair hint into the leading system turn (OpenAI-compat gateways)."""
    call_messages = list(messages)
    if not extra_revision:
        return call_messages
    if call_messages and call_messages[0].role == "system":
        first = call_messages[0]
        call_messages[0] = ChatMessage(
            role="system",
            content=f"{first.content}\n\n{extra_revision}",
            cache_control=first.cache_control,
        )
        return call_messages
    return [ChatMessage(role="system", content=extra_revision), *call_messages]


def _attach_fence_evidence(
    output: ResearcherOutput,
    *,
    task_input: ResearcherInput,
    grounding_degraded: bool,
) -> ResearcherOutput:
    fence_excerpt = _fence_excerpt(task_input)
    if grounding_degraded:
        agent_metrics.record_grounding_degraded(task_input.context_packet.grounding)
        return ResearcherOutput(
            summary=output.summary,
            confidence=output.confidence,
            sources_used=output.sources_used or ("llm_ungrounded",),
            grounding_satisfied=False,
            grounding_degraded=True,
            cannot_answer_without_source=False,
            evidence_excerpt=fence_excerpt,
        )
    if not fence_excerpt:
        return output
    # Synthesis over the uploaded fence: quotes of requisites/PII inside it are
    # citations, not leaks — Critic gets the same body as an allowed source (020).
    return output.model_copy(
        update={
            "evidence_excerpt": fence_excerpt,
            "evidence_attachment_id": _fence_attachment_id(task_input),
        }
    )


async def run_llm_research(
    *,
    config: AgentConfig,
    harness: HarnessPort,
    tool_executor: ToolExecutor,
    mcp_registry: MCPRegistryPort | None,
    mcp_tool_call_repository: McpToolCallRecorderPort | None,
    task_input: ResearcherInput,
    context: AgentContext,
    skill_catalog: str,
    task_id: UUID,
    agent_role: str,
    grounding_degraded: bool = False,
    image_parts: tuple[ImagePart, ...] = (),
    document_parts: tuple[DocumentPart, ...] = (),
    project_agents_md: str = "",
) -> AgentOutput:
    # P4: factual / absent asks over a this-turn fence → measure before LLM dump.
    grounded = _try_value_ground_fence(
        task_input,
        task_id=task_id,
        confidence_threshold=config.confidence_threshold,
    )
    if grounded is not None:
        return await gate_expand_agent_output(
            agent_output=grounded,
            task_input=task_input,
            synthesize=None,
            task_id=task_id,
        )
    sealed = _try_seal_attachment_fence(task_input, task_id=task_id, confidence_threshold=config.confidence_threshold)
    if sealed is not None:
        return await gate_expand_agent_output(
            agent_output=sealed,
            task_input=task_input,
            synthesize=None,
            task_id=task_id,
        )
    skill_references = await hydrate_skill_references(
        catalog_text=skill_catalog,
        user_text=task_input.context_packet.user_text,
        tool_executor=tool_executor,
        mcp_registry=mcp_registry,
        context=context,
        repository=mcp_tool_call_repository,
        response_shape=task_input.context_packet.response_shape,
    )
    fence_body = file_body_from_fence(task_input.context_packet.untrusted_context)
    wants_expand = expand_requested(
        task_input.context_packet.candidate_capabilities,
        transformation=task_input.transformation,
    )
    memory_block = "\n".join(f"- {hint}" for hint in task_input.memory_hints[:4] if str(hint).strip())
    # История — живыми репликами (SPEC-003 §5): модель видит чередование ролей, а служебный
    # протокол `<<<…>>>` в неё не попадает (I4). Бюджет — по целым репликам (I5).
    dialog_messages = (
        limit_history_messages(history_messages(task_input.dialog_window), max_chars=6_000)
        if task_input.dialog_window is not None
        else ()
    )
    user_content = json.dumps(
        _researcher_user_payload(
            task_input,
            skill_references=skill_references,
            grounding_degraded=grounding_degraded,
            fence_body=fence_body,
        ),
        ensure_ascii=False,
    )
    # I4: attachment bodies are tool results (fenced), never the user turn.
    tool_contents = _attached_files_tool_contents(task_input.context_packet.untrusted_context)
    # CMD2 tiers: memory + skill index in context; ask in volatile user turn.
    assembled = PromptAssemblyPolicy.assemble(
        PromptAssemblyParts(
            system_identity=_researcher_system_prompt(
                grounding_degraded=grounding_degraded,
                wants_expand=wants_expand,
                fence_body=fence_body,
                answer_source=str(task_input.context_packet.answer_source or ""),
            ),
            project_agents_md=project_agents_md,
            skill_catalog=skill_catalog,
            memory_block=memory_block,
            tool_contents=tool_contents,
            dialog_messages=dialog_messages,
            thread_meta=f"thread_id={context.thread_id}",
            user_content=user_content,
            image_parts=image_parts,
            document_parts=document_parts,
        )
    )
    messages = list(assembled.messages)

    llm_config = researcher_llm_config(
        config,
        strategy=task_input.context_packet.execution_plan.strategy,
        composer_mode=task_input.context_packet.composer_mode,
    )

    async def _synthesize(extra_revision: str | None = None) -> ResearcherOutput:
        completion = await harness.call_llm(
            llm_config,
            _fold_revision_into_messages(messages, extra_revision),
            response_format="json_schema",
            response_model=ResearcherSynthesisWire,
            max_tokens=researcher_completion_budget(task_input.context_packet.candidate_capabilities),
        )
        return parse_researcher_output(completion.content)

    try:
        output = await _synthesize()
    except BudgetExhaustedError:
        raise
    except Exception:
        logger.exception("researcher LLM stage failed", task_id=str(task_id))
        agent_metrics.record_error(agent_role, "llm_stage_failure")
        return failure_output(
            task_id,
            summary=None,
            error="LLM stage failed in researcher agent",
        )

    output = await maybe_apply_expand_gate(
        output=output,
        task_input=task_input,
        fence_body=fence_body,
        synthesize=_synthesize,
        task_id=task_id,
    )
    output = _attach_fence_evidence(output, task_input=task_input, grounding_degraded=grounding_degraded)

    requires_review = output.confidence < config.confidence_threshold
    if requires_review:
        agent_metrics.record_human_escalation("low_confidence_research")
    status: Literal["success", "failure", "partial"] = "partial" if requires_review else "success"
    return AgentOutput(
        task_id=task_id,
        status=status,
        confidence=output.confidence,
        output=output,
    )


def _researcher_user_payload(
    task_input: ResearcherInput,
    *,
    skill_references: object,
    grounding_degraded: bool,
    fence_body: str,
) -> dict[str, object]:
    expand_on = expand_requested(
        task_input.context_packet.candidate_capabilities,
        transformation=task_input.transformation,
    ) and bool(fence_body)
    # Expand keys first so the model sees the gate contract before prior_answer.
    payload: dict[str, object] = {}
    if expand_on:
        payload["expand_instruction"] = (
            "FIRST PASS — one block per numbered_file_fragments entry. "
            "Template: keep the fragment's own words, then ≤1 short meaning/calc clause "
            "built only from fragment tokens + allowed glue "
            "(означает/начисляется/ограничена/лимит/потолок/расчёт/размер/пеня/штраф). "
            "Do NOT add process/legal invents: заключен/может/подлежат/рассмотрению/"
            "определяется/истекает/участвуют/выступают/перечень/города/двумя/лицами/"
            "обязательств/момента подписания. No new quantities, courts, cities, SKUs, "
            "roles absent from fragments, hedges, passport/type frames. "
            "Locale: answer in the thread language of the brief/prior (RU→RU, UK→UK) even "
            "if the expand ask has English words (tell me more). Cite fragment numbers."
        )
        payload["numbered_file_fragments"] = ExpandAnswerPolicy.numbered_fragments(
            fence_body,
            ask=_expand_ask(task_input),
        )
    payload.update(
        {
            "user_text": task_input.context_packet.user_text,
            "task_kind": task_input.context_packet.task_kind,
            "response_shape": task_input.context_packet.response_shape,
            "requires_mcp": task_input.context_packet.requires_mcp,
            "candidate_capabilities": task_input.context_packet.candidate_capabilities,
            "grounding": task_input.context_packet.grounding,
            "route_plan": task_input.context_packet.route_plan,
            "context_summary": task_input.context_packet.context_summary,
            # attached_files live as role=tool (I4) — never in this user JSON.
            "previous_answer": task_input.prior_context,
            "revision_feedback": task_input.revision_feedback,
            "skill_references": skill_references,
            "retrieval_empty": grounding_degraded,
        }
    )
    return payload


def _attached_files_tool_contents(untrusted_context: str | None) -> tuple[str, ...]:
    """Fence attachment OCR/text for ``role=tool`` (I4); empty when no fence body."""
    raw = (untrusted_context or "").strip()
    if not raw:
        return ()
    return (wrap_untrusted_tool_output(raw, source="attached_files"),)


async def maybe_apply_expand_gate(
    *,
    output: ResearcherOutput,
    task_input: ResearcherInput,
    fence_body: str,
    synthesize: object | None,
    task_id: UUID,
) -> ResearcherOutput:
    """One expand repair or degraded quotes when capability=expand and a fence exists.

    Shared by the LLM path and the MCP success path — without this, ``retrieve_then_reason``
    expand turns skip ExpandAnswerPolicy and formatter-only degrade remains the only gate.
    """
    wants_expand = expand_requested(
        task_input.context_packet.candidate_capabilities,
        transformation=task_input.transformation,
    )
    # Continuity expand only: first-pass (no refers_to_prior) must not run the invent
    # gate — that path replaced live answers with «Углубление недоступно». Sticky
    # analysis/compare follow-ups keep their response_shape and still expand (S5).
    prior = (task_input.prior_context or "").strip()
    shape = (task_input.context_packet.response_shape or "").strip()
    if (
        not wants_expand
        or not fence_body
        or not prior
        or not task_input.refers_to_prior
        or (task_input.transformation or "").strip() != "expand"
    ):
        logger.info(
            "researcher.expand_gate_skipped",
            task_id=str(task_id),
            wants_expand=wants_expand,
            transformation=task_input.transformation,
            refers_to_prior=task_input.refers_to_prior,
            fence_chars=len(fence_body or ""),
            prior_chars=len(prior),
            response_shape=shape or None,
            capabilities=list(task_input.context_packet.candidate_capabilities or ()),
        )
        return output
    prior_locale = ReplyLocalePolicy.resolve(user_text=task_input.prior_context or "") if task_input.prior_context else None
    expand_locale = (
        prior_locale
        if prior_locale and prior_locale != "und"
        else ReplyLocalePolicy.resolve(user_text=task_input.context_packet.user_text)
    )

    repair_call = None
    if synthesize is not None:

        async def _repair(hint: str) -> ResearcherOutput:
            return await synthesize(hint)  # type: ignore[operator]

        repair_call = _repair

    gated, expand_outcome, repair_kind = await apply_expand_gate(
        output=output,
        prior_answer=task_input.prior_context,
        file_body=fence_body,
        locale=expand_locale,
        repair_call=repair_call,
        ask=_expand_ask(task_input),
    )
    logger.info(
        "researcher.expand_outcome",
        task_id=str(task_id),
        outcome=expand_outcome,
        repair_kind=repair_kind,
    )
    return gated


async def gate_expand_agent_output(
    *,
    agent_output: AgentOutput,
    task_input: ResearcherInput,
    synthesize: object | None,
    task_id: UUID,
) -> AgentOutput:
    """Apply expand gate to a finished Researcher AgentOutput (MCP or sealed path)."""
    body = agent_output.output
    if not isinstance(body, ResearcherOutput):
        return agent_output
    fence_body = file_body_from_fence(task_input.context_packet.untrusted_context)
    if not fence_body and (body.evidence_excerpt or "").strip():
        # MCP read_attachment cites the file in evidence_excerpt; never use summary as fence.
        fence_body = (body.evidence_excerpt or "").strip()
    gated = await maybe_apply_expand_gate(
        output=body,
        task_input=task_input,
        fence_body=fence_body,
        synthesize=synthesize,
        task_id=task_id,
    )
    if gated is body:
        return agent_output
    # Extractive/ok gate can raise confidence above the review threshold while the
    # pre-gate AgentOutput stayed ``partial`` — clear stale partial so formatter
    # does not mint «Проверьте ответ» over an honest file-bound expand.
    status: Literal["success", "failure", "partial"] = agent_output.status
    if agent_output.status != "failure":
        if gated.confidence < 0.55:
            status = "partial"
        elif gated.confidence >= 0.7:
            status = "success"
    return agent_output.model_copy(
        update={
            "output": gated,
            "confidence": gated.confidence,
            "status": status,
        }
    )


def _fence_plain_body(task_input: ResearcherInput) -> str:
    fence = (task_input.context_packet.untrusted_context or "").strip()
    if not fence or ResearcherObservationPolicy.evidence_incomplete(fence):
        return ""
    return strip_page_markers(unwrap_read_attachment_text(fence)).strip()


def _try_value_ground_fence(
    task_input: ResearcherInput,
    *,
    task_id: UUID,
    confidence_threshold: float,
) -> AgentOutput | None:
    """P4: factual / absent asks → measured findings from the this-turn fence (no LLM dump)."""
    body = _fence_plain_body(task_input)
    attachment_id = _fence_attachment_id(task_input)
    user_ask = task_input.raw_user_text or task_input.context_packet.user_text
    ask_class = ValueGroundingPolicy.classify_ask(user_ask)
    if not body:
        return None
    if attachment_id is None:
        return None
    if ask_class == "factual_fields":
        measured = worker_result_from_sources(
            answer=user_ask,
            attachment_id=attachment_id,
            source_text=body,
            user_text=user_ask,
            expected_fields=DEFAULT_REQUISITE_FIELDS,
            chunks_inspected=1,
        )
        if not measured.findings:
            return None
        summary = "\n".join(finding.claim for finding in measured.findings)
        confidence = max(confidence_threshold, 0.85)
        output = ResearcherOutput(
            summary=summary[:SUMMARY_MAX_CHARS],
            confidence=confidence,
            sources_used=("attachment:fence", "value_grounding"),
            grounding_satisfied=True,
            evidence_excerpt=body[:SUMMARY_MAX_CHARS],
            evidence_attachment_id=attachment_id,
            measured=measured,
        )
        agent_metrics.record_grounding_satisfied()
        logger.info(
            "researcher.value_ground_fence",
            task_id=str(task_id),
            findings=len(measured.findings),
            status=measured.status,
        )
        return AgentOutput(
            task_id=task_id,
            status="partial" if measured.status == "partial" else "success",
            confidence=confidence,
            output=output,
        )
    folded = user_ask.casefold()
    if ask_class == "other" and (
        "киберстрах" in folded or "cyber" in folded or folded.startswith("есть ли")
    ):
        gap = mint_absent_gap_finding(attachment_id=attachment_id, source_text=body, user_text=user_ask)
        if gap is None:
            return None
        measured = worker_result_from_sources(
            answer=gap.claim,
            attachment_id=attachment_id,
            source_text=body,
            verified=(gap,),
            user_text=user_ask,
            chunks_inspected=1,
        )
        if not measured.findings:
            return None
        output = ResearcherOutput(
            summary=gap.claim,
            confidence=max(confidence_threshold, 0.8),
            sources_used=("attachment:fence", "absent_gap"),
            grounding_satisfied=True,
            evidence_excerpt=body[:SUMMARY_MAX_CHARS],
            evidence_attachment_id=attachment_id,
            measured=measured,
        )
        agent_metrics.record_grounding_satisfied()
        return AgentOutput(task_id=task_id, status="success", confidence=output.confidence, output=output)
    return None


def _try_seal_attachment_fence(
    task_input: ResearcherInput,
    *,
    task_id: UUID,
    confidence_threshold: float,
) -> AgentOutput | None:
    """Deterministic OCR seal for this-turn fences (same SoT as MCP read_attachment).

    Capability ∩ response_shape — not phrase lists in the prompt (055). Analysis
    shapes never seal even when verbatim was mistagged.
    """
    if not FileReferencePolicy.seals_thread_file_body(
        candidate_capabilities=task_input.context_packet.candidate_capabilities,
        response_shape=task_input.context_packet.response_shape,
    ):
        return None
    body = _fence_plain_body(task_input)
    if not body:
        return None
    attachment_id = _fence_attachment_id(task_input)
    if len(body) > SUMMARY_MAX_CHARS:
        body = body[:SUMMARY_MAX_CHARS].rstrip() + "…"
    scored = score_mcp_tool_confidence(is_error=False, summary_chars=len(body))
    confidence = max(confidence_threshold, scored)
    output = ResearcherOutput(
        summary=body,
        confidence=confidence,
        sources_used=("attachment:fence",),
        grounding_satisfied=True,
        evidence_excerpt=body,
        evidence_attachment_id=attachment_id,
    )
    agent_metrics.record_grounding_satisfied()
    status: Literal["success", "failure", "partial"] = "partial" if confidence < confidence_threshold else "success"
    logger.info(
        "researcher.seal_attachment_fence",
        task_id=str(task_id),
        body_chars=len(body),
    )
    return AgentOutput(task_id=task_id, status=status, confidence=confidence, output=output)


def _fence_attachment_id(task_input: ResearcherInput) -> UUID | None:
    """The one attachment this turn's fence names, else ``None`` (SPEC-001 §5).

    Identity is read from the fence header ``source=attachment:<uuid>:<name>`` — the same SoT the
    JIT re-read uses (055/070), never the filename and never the model. Two files in one fence is
    not one attachment: citing either would misattribute the quote, so the turn stays unmeasured
    rather than wrong.
    """
    ids = attachment_ids_from_untrusted_context(task_input.context_packet.untrusted_context)
    if len(ids) != 1:
        return None
    try:
        return UUID(ids[0])
    except ValueError:
        return None


def _fence_excerpt(task_input: ResearcherInput) -> str:
    """This turn's uploaded fence as evidence for constitution PII checks (020).

    Bounded by ``EVIDENCE_EXCERPT_MAX_CHARS`` so a long contract still counts as a
    legitimate source without unbounded state (065).
    """
    from palatium_ai.domain.agents.researcher import EVIDENCE_EXCERPT_MAX_CHARS

    fence = (task_input.context_packet.untrusted_context or "").strip()
    if not fence:
        return ""
    return fence[:EVIDENCE_EXCERPT_MAX_CHARS]
