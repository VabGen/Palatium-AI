# src/palatium_ai/application/agents/intent_classifier/agent.py

"""IntentClassifier — BaseAgent implementation (030)."""

from __future__ import annotations

import json

from typing import TYPE_CHECKING

from palatium_ai.application.agents.intent_classifier.config import (
    INTENT_CLASSIFIER_INCOMPLETE_REPAIR_TOKENS,
    INTENT_CLASSIFIER_MAX_OUTPUT_TOKENS,
)
from palatium_ai.application.agents.intent_classifier.parsing import parse_classifier_output
from palatium_ai.application.agents.intent_classifier.prompts import INTENT_CLASSIFIER_SYSTEM_PROMPT
from palatium_ai.application.agents.intent_classifier.schema import IntentClassificationWire
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.observability.tracing import traceable
from palatium_ai.core.resilience import CircuitOpenError
from palatium_ai.domain.agents.base import BaseAgent
from palatium_ai.domain.agents.intent import IntentClassifierOutput
from palatium_ai.domain.agents.messages import AgentInput, AgentOutput
from palatium_ai.domain.hitl.choice_resume import ChoiceResumePolicy
from palatium_ai.domain.llm.errors import EmptyLLMCompletionError, LLMRefusalError
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion, completion_outcome
from palatium_ai.domain.policies.intent_retry import INTENT_FAILURE_PREFIX, IntentFailureKind
from palatium_ai.domain.policies.llm_retry import is_transient_llm_error
from palatium_ai.domain.policies.prompt_assembly import PromptAssemblyParts, PromptAssemblyPolicy
from palatium_ai.domain.policies.turn_budget import BudgetExhaustedError

if TYPE_CHECKING:
    from palatium_ai.domain.agents.agent_config import AgentConfig

logger = get_logger(__name__)


class IntentClassifierAgent(BaseAgent):
    """Classifies user intent. LLM only via Harness (except deterministic HITL resume)."""

    @property
    def config(self) -> AgentConfig:
        return self._config

    def get_required_context_keys(self) -> list[str]:
        return [
            "continuation_kind",
            "has_prior_dialog",
            "has_thread_files",
            "attachment_count",
            "attachment_kinds",
            "project_agents_md",
        ]

    def get_available_tools(self) -> list[str]:
        return []

    async def verify(self, output: AgentOutput) -> bool:
        """Axis consistency gate after parse coercions (055 residual invariants)."""
        if not isinstance(output.output, IntentClassifierOutput):
            return False
        body = output.output
        if body.task_kind in {"social_conversation", "identity_question"} and body.requires_mcp:
            return False
        if body.task_kind in {"social_conversation", "identity_question"} and body.grounding == "required":
            return False
        if body.memory_mutation != "none" and not body.memory_text.strip():
            return False
        return not (body.residual_ask and body.memory_mutation == "none")

    @traceable(name="intent_classifier.run")
    async def run(self, input: AgentInput) -> AgentOutput:
        agent_metrics.record_node_execution(self._config.role, "run")

        # Intent-first graph: HITL envelope must not hit the LLM (Contextualizer rewrites later).
        hitl_resume = ChoiceResumePolicy.try_parse_graph_user_text(input.instruction)
        if hitl_resume is not None:
            agent_metrics.record_node_execution(self._config.role, "hitl_resume_passthrough")
            output = IntentClassifierOutput(
                task_kind="clarification_needed",
                requires_mcp=False,
                requires_user_choice=False,
                underspecification_kind="none",
                candidate_capabilities=(),
                confidence=1.0,
                reasoning=(f"deterministic HITL choice resume kind={hitl_resume.resume_kind} action_id={hitl_resume.action_id}"),
            )
            return AgentOutput(
                task_id=input.task_id,
                status="success",
                confidence=output.confidence,
                output=output,
            )

        continuation_kind = input.context.get("continuation_kind") or None
        has_prior_dialog = input.context.get("has_prior_dialog", "false").lower() == "true"
        has_thread_files = input.context.get("has_thread_files", "false").lower() == "true"
        attachment_count = _int_from_context(input.context.get("attachment_count"))
        attachment_kinds = tuple(kind for kind in (input.context.get("attachment_kinds") or "").split(",") if kind)
        assembled = PromptAssemblyPolicy.assemble(
            PromptAssemblyParts(
                system_identity=INTENT_CLASSIFIER_SYSTEM_PROMPT,
                project_agents_md=input.context.get("project_agents_md", ""),
                user_content=json.dumps(
                    {
                        "text": input.instruction,
                        "continuation_kind": continuation_kind,
                        "has_prior_dialog": has_prior_dialog,
                        "has_thread_files": has_thread_files,
                        # Only the axes the model must label — never file content (020).
                        "attachment_count": attachment_count,
                        "attachment_kinds": list(attachment_kinds),
                    },
                    ensure_ascii=False,
                ),
            )
        )
        messages = list(assembled.messages)
        try:
            completion = await self._classify_with_incomplete_repair(input, messages)
            if completion_outcome(completion.finish_reason) == "refusal":
                agent_metrics.record_error(self._config.role, "LLMRefusal")
                return _failure_output(
                    input,
                    kind="refusal",
                    detail=f"model refused the classification (finish_reason={completion.finish_reason})",
                )
            parsed = parse_classifier_output(completion.content, has_thread_files=has_thread_files)
        except BudgetExhaustedError:
            # SPEC-007: the turn is out of calls — "return a failure output" would let the
            # graph keep prompting a model that has no allowance left.
            raise
        except Exception as exc:  # noqa: BLE001  # returns typed AgentOutput failure; nothing propagates (030.8)
            agent_metrics.record_error(self._config.role, type(exc).__name__)
            # D9-2: the node can only retry what it can name. An unrecognised error stays
            # untagged → no retry (fail-closed), instead of a guess that spends a call.
            return _failure_output(input, kind=_intent_failure_kind(exc), detail=str(exc))

        return AgentOutput(
            task_id=input.task_id,
            status="success",
            confidence=parsed.confidence,
            output=parsed,
        )

    async def _classify_once(self, messages: list[ChatMessage], *, max_tokens: int) -> LLMCompletion:
        return await self._harness.call_llm(
            self._config,
            messages,
            response_format="json_schema",
            response_model=IntentClassificationWire,
            max_tokens=max_tokens,
        )

    async def _classify_with_incomplete_repair(
        self,
        input: AgentInput,
        messages: list[ChatMessage],
    ) -> LLMCompletion:
        """One call, then at most one wider-budget repair for ``finish_reason=length``.

        Graph-level D9-2 retry is often ``not_retryable`` via ``latency_guard`` after a
        long truncated first call; repairing here keeps the turn labelled without
        dumping ``whole_set`` fences into the writer.
        """
        _ = input  # kept for call-site symmetry / future audit fields on the log line
        completion = await self._classify_once(messages, max_tokens=INTENT_CLASSIFIER_MAX_OUTPUT_TOKENS)
        if completion_outcome(completion.finish_reason) != "incomplete":
            return completion
        logger.warning(
            "intent_classifier.incomplete_repair",
            finish_reason=completion.finish_reason,
            first_max_tokens=INTENT_CLASSIFIER_MAX_OUTPUT_TOKENS,
            repair_max_tokens=INTENT_CLASSIFIER_INCOMPLETE_REPAIR_TOKENS,
        )
        return await self._classify_once(messages, max_tokens=INTENT_CLASSIFIER_INCOMPLETE_REPAIR_TOKENS)


def _int_from_context(raw: object) -> int:
    """Context values arrive as strings (AgentInput.context is ``dict[str, str]``)."""
    if isinstance(raw, int):
        return max(0, raw)
    if isinstance(raw, str) and raw.strip().lstrip("+-").isdigit():
        return max(0, int(raw.strip()))
    return 0


def _intent_failure_kind(exc: BaseException) -> IntentFailureKind | None:
    """Name a failure the D9-2 node may retry; ``None`` means "do not spend a call".

    The order matters: an open breaker and a refusal are answers, not outages, and a
    ``ValueError`` here is almost always the parser rejecting a truncated body — retrying
    that is the whole point of the D9-2 retry, while ``is_transient_llm_error`` treats
    ``ValueError`` as permanent because *its* callers re-send the same bad payload.
    """
    if isinstance(exc, CircuitOpenError):
        return "circuit_open"
    if isinstance(exc, LLMRefusalError):
        return "refusal"
    if isinstance(exc, EmptyLLMCompletionError):
        return "refusal" if completion_outcome(exc.finish_reason) == "refusal" else "transient"
    if isinstance(exc, TimeoutError):
        return "timeout"
    # ``json.JSONDecodeError`` and pydantic ``ValidationError`` are both ``ValueError``.
    if isinstance(exc, ValueError):
        return "invalid_json"
    if is_transient_llm_error(exc):
        return "transient"
    return None


def _failure_output(input: AgentInput, *, kind: IntentFailureKind | None, detail: str) -> AgentOutput:
    """Failure payload; the kind rides in the message so the node needs no second DTO."""
    message = f"{INTENT_FAILURE_PREFIX}{kind}: {detail}" if kind is not None else detail
    return AgentOutput(
        task_id=input.task_id,
        status="failure",
        confidence=0.0,
        output=_empty_intent_output(),
        # Trimmed: a provider error may echo a fragment of the request, and this string
        # travels to logs and audit rows (020).
        error_message=message[:500],
    )


def _empty_intent_output() -> IntentClassifierOutput:
    return IntentClassifierOutput(
        task_kind="clarification_needed",
        requires_mcp=False,
        requires_user_choice=False,
        underspecification_kind="none",
        candidate_capabilities=(),
        grounding="optional",
        grounding_reason="",
        confidence=0.0,
        reasoning="failure",
    )
