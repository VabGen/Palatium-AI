# src/palatium_ai/application/agents/researcher/bounded_loop.py

"""ADR 0033 (P5): bounded model-driven tool selection for ONE intent, behind a flag.

The graph stays the safety skeleton (Intent → Worker → Critic → Formatter): this module
only changes *how the Worker plans its retrieval* for ``knowledge_request`` when
``ORCHESTRATION_BOUNDED_TOOL_SELECTION`` is on. Three properties keep it a bounded loop
rather than an open ReAct agent:

* **closed candidate set** — the menu is ``MCPCapabilityIndex.discover()`` filtered to
  read-only, non-HITL bindings. ToolPolicy, Host pins and the bearer actor binding are
  the same code paths the pipeline uses (``invoke_mcp_tool`` / ``ensure_mcp_hitl_approval``);
* **validation before execution** — every picked step is checked against the descriptor
  and against the ids earlier observations returned (``domain.mcp.bounded_selection``);
  any violation stops the loop and the shipped pipeline answers instead;
* **budget in ``policy.yaml``** — hops / selection calls / tokens / wall clock per intent.
  The stop reason is recorded once and travels to ``agent.turn.trace``.

The answer itself is still written by the existing synthesis seam
(``mcp_outcome_to_output`` over the chosen tool's frozen envelope), so I1/I3 evidence
measurement, the P4 unread sweep and the Formatter's contract are unchanged.
"""

from __future__ import annotations

import json

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal
from uuid import UUID

from palatium_ai.application.agents.researcher.config import researcher_llm_config
from palatium_ai.application.agents.researcher.mcp_path import (
    ensure_mcp_hitl_approval,
    fetch_mcp_descriptor,
    invoke_mcp_tool,
    mcp_outcome_to_output,
)
from palatium_ai.application.agents.researcher.outcomes import failure_output
from palatium_ai.application.agents.researcher.parsing import mcp_joined_text
from palatium_ai.application.orchestration.policy import (
    ToolSelectionBudget,
    tool_selection_budget,
    turn_policy_with_tool_loop,
)
from palatium_ai.application.orchestration.turn_budget import raise_current_turn_budget
from palatium_ai.application.services.connector_tool_access import allowed_connector_servers
from palatium_ai.application.tools.mcp import MCPToolCallOutcome
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.observability.tool_selection_trace import (
    record_tool_selection,
    set_tool_selection_verdict,
)
from palatium_ai.domain.agents.messages import AgentOutput
from palatium_ai.domain.agents.researcher import ResearcherInput, ResearcherOutput
from palatium_ai.domain.attachments.citations import attachment_ids_from_untrusted_context
from palatium_ai.domain.mcp.bounded_selection import (
    AcceptedStep,
    BoundedStepWire,
    StepRejection,
    ToolCandidate,
    candidate_menu,
    dedupe_candidates,
    observation_ids,
    resolve_chosen_tool,
    validate_step_arguments,
)
from palatium_ai.domain.mcp.tool_policy import resolve_platform_pin
from palatium_ai.domain.memory.tool_output import wrap_untrusted_tool_output
from palatium_ai.domain.policies.prompt_assembly import PromptAssemblyParts, PromptAssemblyPolicy
from palatium_ai.domain.policies.turn_budget import BudgetExhaustedError
from palatium_ai.domain.turn.task_state import TaskState, TaskStatePolicy

if TYPE_CHECKING:
    from palatium_ai.application.agents.researcher.mcp_path import McpPathDeps
    from palatium_ai.domain.agents.contracts import AgentContext
    from palatium_ai.domain.llm.models import ChatMessage, DocumentPart, ImagePart
    from palatium_ai.domain.mcp.models import MCPToolDescriptor

logger = get_logger(__name__)

_PLATFORM_SERVER = "platform"
_READ_ATTACHMENT_TOOL = "read_attachment"

#: Machine code for the honest exit after the verifier's single retry failed to close the
#: goal. The graph maps the code to its terminal writer — no prose is authored here (I7).
BOUNDED_LOOP_GOAL_UNCLOSED = "bounded_loop_goal_unclosed"

#: A body this large is evidence: an answer with zero findings over it is refusal-shaped
#: and gets the one verifier retry (the P4 absent-field path mints a gap finding instead).
_MIN_EVIDENCE_CHARS = 400

#: Internal revision feedback for the retry — never shown to the user.
_EVIDENCE_EXISTS_HINT = (
    "в наблюдениях инструментов есть данные по вопросу; ответь по ним с дословными цитатами и не отказывайся от ответа"
)

BOUNDED_SELECTION_SYSTEM_PROMPT = """\
Ты выбираешь следующий безопасный шаг поиска данных для вопроса пользователя.

Правила:
- Инструменты выбираются ТОЛЬКО из закрытого списка candidates. Других инструментов нет.
- Идентификаторы (attachment_id, document_id и подобные) бери дословно из observations.
  Идентификатор, которого нет в observations, — выдуманный, и такой шаг будет отклонён.
- Не отвечай по памяти: если в observations нет ответа на вопрос, вызови инструмент.
- goal_satisfied=true ставь только тогда, когда observations действительно содержат ответ.
- Если данных достаточно, верни action="answer" (текст ответа напишет следующий шаг).
- Если без уточнения пользователя двигаться некуда, верни action="need_user" и причину в reason.
- Шаги ограничены: budget.hops_left и budget.tokens_left. При нуле новый вызов не выбирай.
"""

DeliveryAction = Literal["pass", "retry", "honest_exit"]


@dataclass(frozen=True, slots=True)
class LoopObservation:
    """One executed hop: the frozen envelope plus the prompt-sized view of its text."""

    server: str
    tool: str
    ok: bool
    text: str
    outcome: MCPToolCallOutcome

    @property
    def ref(self) -> str:
        return f"{self.server}.{self.tool}"


@dataclass(frozen=True, slots=True)
class LoopRun:
    """What the loop did, independent of what the answer turned out to be."""

    stop_reason: str
    hops: int
    llm_calls: int
    tokens: int
    observations: tuple[LoopObservation, ...] = ()
    rejection: str = ""


@dataclass(frozen=True, slots=True)
class DeliveryVerdict:
    """The pre-delivery check of ADR 0033: does this answer close the initial goal?"""

    action: DeliveryAction
    hint: str = ""
    code: str = ""


async def try_bounded_tool_loop(
    deps: McpPathDeps,
    task_input: object,
    context: AgentContext,
    task_uuid: UUID,
    *,
    image_parts: tuple[ImagePart, ...] = (),
    document_parts: tuple[DocumentPart, ...] = (),
) -> AgentOutput | None:
    """Run the bounded loop for an eligible turn; ``None`` means «use the pipeline».

    ``None`` is the rollback and the safety valve: no table budget, no candidates, no
    executed hop, a rejected step, or an answer the verifier could not close all return
    the turn to the shipped one-shot path — the flag can only make the worker *try* the
    loop, never leave a turn unanswered.
    """
    if not isinstance(task_input, ResearcherInput):
        msg = f"expected ResearcherInput, got {type(task_input).__name__}"
        raise TypeError(msg)
    if not deps.bounded_tool_selection:
        return None
    kind = task_input.context_packet.task_kind
    budget = tool_selection_budget(kind)
    if budget is None or not _turn_needs_tools(task_input):
        logger.info(
            "researcher.bounded_loop.skipped",
            reason="no_budget" if budget is None else "no_tool_need",
            task_kind=kind,
            requires_mcp=task_input.context_packet.requires_mcp,
            plan_tool_call=task_input.context_packet.execution_plan.requires_tool_call,
        )
        return None
    candidates = await _read_only_candidates(deps, user_id=context.user_id)
    if not candidates:
        logger.info("researcher.bounded_loop.skipped", reason="no_candidates", task_kind=kind)
        _record(LoopRun(stop_reason="no_candidates", hops=0, llm_calls=0, tokens=0), deps=deps)
        return None

    raised = turn_policy_with_tool_loop(kind)
    if raised is not None:
        raise_current_turn_budget(raised)

    goal = _goal_for(task_input)
    run, terminal = await _run_steps(
        deps,
        task_input,
        context,
        task_uuid,
        budget,
        candidates=candidates,
        goal=goal,
        known_ids=_seed_ids(task_input),
    )
    _record(run, deps=deps)
    if terminal is not None:
        return terminal
    final = _final_observation(run.observations)
    if final is None:
        return None
    output = await mcp_outcome_to_output(
        deps,
        task_input,
        final.outcome,
        final.server,
        final.tool,
        task_uuid,
        image_parts=image_parts,
        document_parts=document_parts,
    )
    return await _verify_delivery(
        deps,
        task_input,
        output,
        final,
        task_uuid,
        goal=goal,
        evidence_chars=sum(len(item.text) for item in run.observations if item.ok),
        image_parts=image_parts,
        document_parts=document_parts,
    )


def _turn_needs_tools(task_input: ResearcherInput) -> bool:
    """A turn that already holds its evidence must not be re-planned into a tool call."""
    packet = task_input.context_packet
    return bool(packet.requires_mcp or packet.execution_plan.requires_tool_call)


async def _read_only_candidates(deps: McpPathDeps, *, user_id: str | None) -> tuple[ToolCandidate, ...]:
    """The closed set: capability-index bindings that are read-only and need no HITL.

    Filtering happens here, not in the prompt: a write tool or a HITL-gated tool is never
    a candidate, so «модель выбрала запись» is not a reachable state (ADR 0033 keeps the
    HITL gate exactly where it was). ``user_id`` — личность хода: коннекторы без связи
    у этого пользователя в набор не попадают (S4.4).
    """
    try:
        allowed_servers = await allowed_connector_servers(deps.connector_access, user_id=user_id)
        bindings = await deps.capability_index.discover(allowed_servers=allowed_servers)
    except Exception:
        logger.warning("researcher.bounded_loop.discovery_failed", exc_info=True)
        return ()
    candidates = [
        ToolCandidate(server=binding.server_name, tool=binding.tool_name, description=binding.description)
        for binding in bindings
        if binding.side_effect == "read" and not binding.requires_hitl
    ]
    return dedupe_candidates(candidates)


def _goal_for(task_input: ResearcherInput) -> TaskState:
    """The loop's initial goal: the user's own ask, minted by the domain policy.

    The graph's ``TaskState`` may also hold an earlier goal; the loop only needs the goal
    *this* planning run must close, and a continue shell would not mint one (the pipeline
    already folds the open goal into the effective ask).
    """
    ask = task_input.raw_user_text or task_input.context_packet.user_text
    return TaskStatePolicy.apply_user_turn(None, thread_id="bounded-loop", user_text=ask)


def _seed_ids(task_input: ResearcherInput) -> set[str]:
    """Ids the loop may reuse before any hop: the ones the turn's fence already names."""
    ids = attachment_ids_from_untrusted_context(task_input.context_packet.untrusted_context)
    return {value.casefold() for value in ids}


def _step_messages(
    task_input: ResearcherInput,
    *,
    candidates: tuple[ToolCandidate, ...],
    observations: tuple[LoopObservation, ...],
    budget: ToolSelectionBudget,
    tokens_left: int,
    goal: TaskState,
) -> list[ChatMessage]:
    """One selection prompt: the menu and the observations are tool-role text (I4)."""
    payload = {
        "user_text": task_input.context_packet.user_text,
        "user_goal": goal.user_goal,
        "goal_terms": list(goal.key_terms),
        "budget": {
            "hops_left": max(budget.max_tool_hops - len(observations), 0),
            "tokens_left": max(tokens_left, 0),
        },
        "steps_used": len(observations),
    }
    tool_contents: list[str] = [wrap_untrusted_tool_output(candidate_menu(candidates), source="tool_candidates")]
    if observations:
        tool_contents.append(wrap_untrusted_tool_output(_render_observations(observations), source="tool_observations"))
    assembled = PromptAssemblyPolicy.assemble(
        PromptAssemblyParts(
            system_identity=BOUNDED_SELECTION_SYSTEM_PROMPT,
            tool_contents=tuple(tool_contents),
            user_content=json.dumps(payload, ensure_ascii=False),
        )
    )
    return list(assembled.messages)


def _render_observations(observations: tuple[LoopObservation, ...]) -> str:
    parts = []
    for index, observation in enumerate(observations, start=1):
        status = "ok" if observation.ok else "error"
        parts.append(f"[{index}] {observation.ref} ({status})\n{observation.text}")
    return "\n\n".join(parts)


async def _run_steps(  # noqa: C901 — one bounded loop: selection, validation, execution
    deps: McpPathDeps,
    task_input: ResearcherInput,
    context: AgentContext,
    task_uuid: UUID,
    budget: ToolSelectionBudget,
    *,
    candidates: tuple[ToolCandidate, ...],
    goal: TaskState,
    known_ids: set[str],
) -> tuple[LoopRun, AgentOutput | None]:
    """Selection → call → assessment, bounded by the table's dials (ADR 0033)."""
    observations: list[LoopObservation] = []
    steps: list[str] = []
    llm_calls = 0
    tokens = 0
    rejection = ""
    llm_config = researcher_llm_config(
        deps.config,
        strategy=task_input.context_packet.execution_plan.strategy,
        composer_mode=task_input.context_packet.composer_mode,
    )
    stop_reason = "hop_budget"
    while True:
        if len(observations) >= budget.max_tool_hops:
            stop_reason = "hop_budget"
            break
        if llm_calls >= budget.max_llm_calls:
            stop_reason = "step_budget"
            break
        if tokens >= budget.max_tokens:
            stop_reason = "token_budget"
            break
        completion = await deps.harness.call_llm(
            llm_config,
            _step_messages(
                task_input,
                candidates=candidates,
                observations=tuple(observations),
                budget=budget,
                tokens_left=budget.max_tokens - tokens,
                goal=goal,
            ),
            response_format="json_schema",
            response_model=BoundedStepWire,
            max_tokens=budget.max_step_completion_tokens,
        )
        llm_calls += 1
        tokens += int(completion.usage.total_tokens)
        step = _parse_step(completion.content)
        if step is None:
            stop_reason = "invalid_step"
            break
        if step.goal_satisfied or step.action == "answer":
            stop_reason = "goal_satisfied" if observations else "no_evidence"
            break
        if step.action == "need_user":
            stop_reason = "needs_user"
            break
        executed = await _execute_step(
            deps,
            task_input,
            context,
            task_uuid,
            candidates,
            step,
            known_ids=known_ids,
            budget=budget,
        )
        if isinstance(executed, StepRejection):
            logger.info("researcher.bounded_loop.rejected", code=executed.code, detail=executed.detail)
            stop_reason, rejection = "invalid_step", executed.code
            break
        if not isinstance(executed, LoopObservation):
            # HITL refusal / RBAC denial / executor failure: the pipeline's own output.
            run = LoopRun(
                stop_reason="tool_error",
                hops=len(observations),
                llm_calls=llm_calls,
                tokens=tokens,
                observations=tuple(observations),
            )
            logger.info(
                "researcher.bounded_loop.stopped",
                stop_reason="tool_error",
                hops=len(observations),
                llm_calls=llm_calls,
                tokens=tokens,
                steps=steps,
            )
            return run, executed
        observations.append(executed)
        steps.append(executed.ref)
        if not executed.ok:
            stop_reason = "tool_error"
            break
        known_ids.update(observation_ids(executed.text))

    logger.info(
        "researcher.bounded_loop.stopped",
        stop_reason=stop_reason,
        hops=len(observations),
        llm_calls=llm_calls,
        tokens=tokens,
        steps=steps,
        rejection=rejection,
        hop_ceiling=budget.max_tool_hops,
        call_ceiling=budget.max_llm_calls,
        token_ceiling=budget.max_tokens,
    )
    return (
        LoopRun(
            stop_reason=stop_reason,
            hops=len(observations),
            llm_calls=llm_calls,
            tokens=tokens,
            observations=tuple(observations),
            rejection=rejection,
        ),
        None,
    )


def _parse_step(content: str) -> BoundedStepWire | None:
    try:
        return BoundedStepWire.model_validate_json(content)
    except Exception:  # noqa: BLE001 — a malformed step is a value, not a crash
        logger.warning("researcher.bounded_loop.step_unparsable")
        return None


async def _execute_step(
    deps: McpPathDeps,
    task_input: ResearcherInput,
    context: AgentContext,
    task_uuid: UUID,
    candidates: tuple[ToolCandidate, ...],
    step: BoundedStepWire,
    *,
    known_ids: set[str],
    budget: ToolSelectionBudget,
) -> LoopObservation | StepRejection | AgentOutput:
    """Validate the step against its descriptor, then run it through the pipeline's call."""
    chosen = resolve_chosen_tool(step, candidates)
    if isinstance(chosen, StepRejection):
        return chosen
    descriptor = await fetch_mcp_descriptor(deps, deps.mcp_registry, chosen.server, chosen.tool, task_input.task_id)
    if descriptor is None:
        return StepRejection(code="unknown_tool", detail=f"{chosen.ref} has no descriptor")
    candidate = _with_argument_surface(chosen, descriptor)
    accepted = validate_step_arguments(step, candidate, known_ids=known_ids)
    if isinstance(accepted, StepRejection):
        return accepted
    return await _invoke_step(deps, task_input, context, task_uuid, accepted, descriptor, budget=budget)


def _with_argument_surface(candidate: ToolCandidate, descriptor: MCPToolDescriptor) -> ToolCandidate:
    """The descriptor's property names are the only keys a step may fill."""
    properties = descriptor.input_schema.get("properties", {})
    names = tuple(str(key) for key in properties) if isinstance(properties, dict) else ()
    return ToolCandidate(
        server=candidate.server,
        tool=candidate.tool,
        description=candidate.description,
        property_names=names,
    )


async def _invoke_step(
    deps: McpPathDeps,
    task_input: ResearcherInput,
    context: AgentContext,
    task_uuid: UUID,
    accepted: AcceptedStep,
    descriptor: MCPToolDescriptor,
    *,
    budget: ToolSelectionBudget,
) -> LoopObservation | AgentOutput:
    server_name, tool_name = accepted.candidate.server, accepted.candidate.tool
    approval_failure = ensure_mcp_hitl_approval(
        deps,
        task_input,
        server_name,
        tool_name,
        descriptor,
        accepted.arguments,
        task_uuid,
    )
    if approval_failure is not None:
        return approval_failure
    outcome = await invoke_mcp_tool(
        deps,
        task_input,
        context,
        server_name,
        tool_name,
        accepted.arguments,
        deps.mcp_registry,
        task_uuid,
        allow_unpinned=resolve_platform_pin(descriptor, server_name=server_name) is None,
    )
    if isinstance(outcome, AgentOutput):
        return outcome
    text = mcp_joined_text(outcome)[: budget.max_observation_chars]
    ok = not outcome.is_error and outcome.error_code is None
    return LoopObservation(server=server_name, tool=tool_name, ok=ok, text=text, outcome=outcome)


def _final_observation(observations: tuple[LoopObservation, ...]) -> LoopObservation | None:
    """The envelope the answer is written over: a file read when the loop made one.

    A ``read_attachment`` envelope carries ``attachment_id`` and the synthesis seam lifts
    it into the evidence (I1). A search envelope is the pipeline's own answer source, so
    it is the fallback — never a guess about which of several hops "is" the evidence.
    """
    for observation in reversed(observations):
        if observation.ok and observation.server == _PLATFORM_SERVER and observation.tool == _READ_ATTACHMENT_TOOL:
            return observation
    for observation in reversed(observations):
        if observation.ok:
            return observation
    return None


async def _verify_delivery(
    deps: McpPathDeps,
    task_input: ResearcherInput,
    output: AgentOutput,
    final: LoopObservation,
    task_uuid: UUID,
    *,
    goal: TaskState,
    evidence_chars: int,
    image_parts: tuple[ImagePart, ...],
    document_parts: tuple[DocumentPart, ...],
) -> AgentOutput:
    """Pre-delivery verifier: one retry over the same envelope, then the honest exit."""
    verdict = judge_delivery(output, goal=goal, evidence_chars=evidence_chars)
    if verdict.action == "pass":
        set_tool_selection_verdict("held")
        return output
    logger.info("researcher.bounded_loop.verifier_retry", code=verdict.code, task_id=str(task_uuid))
    retried = await _resynthesize(
        deps,
        task_input,
        final,
        task_uuid,
        hint=verdict.hint,
        image_parts=image_parts,
        document_parts=document_parts,
    )
    if retried is not None and judge_delivery(retried, goal=goal, evidence_chars=evidence_chars).action == "pass":
        set_tool_selection_verdict("revised")
        return retried
    set_tool_selection_verdict("miss_exhausted")
    return failure_output(task_uuid, summary=None, error=BOUNDED_LOOP_GOAL_UNCLOSED)


async def _resynthesize(
    deps: McpPathDeps,
    task_input: ResearcherInput,
    final: LoopObservation,
    task_uuid: UUID,
    *,
    hint: str,
    image_parts: tuple[ImagePart, ...],
    document_parts: tuple[DocumentPart, ...],
) -> AgentOutput | None:
    """One more synthesis over the SAME envelope, with the verifier's hint (no new hop)."""
    patched = task_input.model_copy(update={"revision_feedback": hint})
    try:
        return await mcp_outcome_to_output(
            deps,
            patched,
            final.outcome,
            final.server,
            final.tool,
            task_uuid,
            image_parts=image_parts,
            document_parts=document_parts,
        )
    except BudgetExhaustedError:
        raise
    except Exception:
        logger.warning("researcher.bounded_loop.retry_failed", exc_info=True)
        return None


def judge_delivery(output: AgentOutput, *, goal: TaskState, evidence_chars: int) -> DeliveryVerdict:
    """ADR 0033 verdict: does the draft close the goal, and is it not a refusal over data?

    Two failures the loop may produce and the graph cannot see yet:

    * the answer drifted off the initial goal → one retry with the goal's key terms;
    * the answer holds the goal words but wrote no finding over a body that plainly has
      content → refusal-shaped, one retry with «данные есть, ответь по ним».

    A ``failure``/non-Researcher output passes through: that is the pipeline's own honest
    path, and rewriting it here would be the second writer I11 forbids.
    """
    if output.status == "failure":
        return DeliveryVerdict(action="pass")
    body = output.output
    if not isinstance(body, ResearcherOutput):
        return DeliveryVerdict(action="pass")
    summary = body.summary.strip()
    has_evidence = evidence_chars >= _MIN_EVIDENCE_CHARS
    if not TaskStatePolicy.answer_holds_goal(summary, goal):
        if not has_evidence:
            # Nothing to re-synthesize over: the honest «не найдено» answer cannot carry the
            # goal's words by design, and a retry without evidence is how a guess gets minted.
            return DeliveryVerdict(action="pass")
        return DeliveryVerdict(
            action="retry",
            hint=TaskStatePolicy.topic_revision_hint(goal),
            code="goal_not_held",
        )
    if body.findings or not has_evidence:
        return DeliveryVerdict(action="pass")
    return DeliveryVerdict(action="retry", hint=_EVIDENCE_EXISTS_HINT, code="refusal_over_evidence")


def _record(run: LoopRun, *, deps: McpPathDeps) -> None:
    record_tool_selection(
        stop_reason=run.stop_reason,
        hops=run.hops,
        llm_calls=run.llm_calls,
        tokens=run.tokens,
        steps=tuple(observation.ref for observation in run.observations),
        rejection=run.rejection,
    )
    agent_metrics.record_node_execution(deps.agent_role, f"bounded_loop_{run.stop_reason or 'skipped'}")


__all__ = [
    "BOUNDED_LOOP_GOAL_UNCLOSED",
    "BOUNDED_SELECTION_SYSTEM_PROMPT",
    "DeliveryVerdict",
    "LoopObservation",
    "LoopRun",
    "judge_delivery",
    "try_bounded_tool_loop",
]
