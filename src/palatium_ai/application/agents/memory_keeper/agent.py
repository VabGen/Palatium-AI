# src/palatium_ai/application/agents/memory_keeper/agent.py

"""MemoryKeeper — BaseAgent implementation (030)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from palatium_ai.application.agents.memory_keeper.config import MAX_EXISTING_MEMORIES, MEMORY_KINDS
from palatium_ai.application.agents.memory_keeper.parsing import (
    decode_memory_keeper_input,
    filter_unsupported_facts,
    parse_memory_keeper_output,
)
from palatium_ai.application.agents.memory_keeper.prompts import MEMORY_KEEPER_SYSTEM_PROMPT
from palatium_ai.application.agents.memory_keeper.schema import MemoryCandidatesWire
from palatium_ai.core.logging import bind_log_context, get_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.observability.tracing import traceable
from palatium_ai.core.prompting.fences import fence
from palatium_ai.domain.agents.base import BaseAgent
from palatium_ai.domain.agents.memory_keeper import MemoryKeeperOutput
from palatium_ai.domain.agents.messages import AgentInput, AgentOutput
from palatium_ai.domain.memory.tool_output import wrap_untrusted_tool_output
from palatium_ai.domain.policies.prompt_assembly import PromptAssemblyParts, PromptAssemblyPolicy
from palatium_ai.domain.policies.turn_budget import BudgetExhaustedError

if TYPE_CHECKING:
    from palatium_ai.domain.agents.agent_config import AgentConfig

logger = get_logger(__name__)

LLM_STAGE_FAILURE = "memory_keeper_llm_stage_failure"


class MemoryKeeperAgent(BaseAgent):
    """Consolidates transcript into ADD-only memory candidates (sleep-time, off hot path)."""

    @property
    def config(self) -> AgentConfig:
        return self._config

    def get_required_context_keys(self) -> list[str]:
        return [
            "thread_id",
            "transcript_excerpt",
            "existing_memory_texts_json",
        ]

    def get_available_tools(self) -> list[str]:
        return []

    async def verify(self, output: AgentOutput) -> bool:
        """Reject empty-text or out-of-taxonomy facts that slipped past parsing."""
        if not isinstance(output.output, MemoryKeeperOutput):
            return False
        for fact in output.output.facts:
            if not fact.text.strip():
                return False
            if fact.kind not in MEMORY_KINDS:
                return False
        return True

    @traceable(name="memory_keeper.run")
    async def run(self, input: AgentInput) -> AgentOutput:
        """Bind the extract job's correlation ids, then run the extraction.

        The sleep-time job is not a chat turn, so it gets a ``trace_id`` (``extract-<job>``)
        and the thread as ``session_id`` — and deliberately no ``turn_id``: an extract job
        must not look like a user turn in turn-level metrics. Without this binding the nine
        calls in the H0 window carried neither trace nor turn (audit T2/T5: 'no_trace'),
        so their cost could not be attributed to any unit of work at all.
        """
        context = input.context if isinstance(input.context, dict) else {}
        thread_id = str(context.get("thread_id") or "").strip() or None
        with bind_log_context(trace_id=str(input.trace_id), session_id=thread_id):
            return await self._run(input)

    async def _run(self, input: AgentInput) -> AgentOutput:
        agent_metrics.record_node_execution(self._config.role, "run")
        # Sleep-time extract is the only production caller (060); tag for log triage.
        path = "extract_job" if str(input.trace_id).startswith("extract-") else "other"
        logger.info(
            "memory_keeper.run",
            path=path,
            task_id=str(input.task_id),
            trace_id=input.trace_id,
        )
        task_input = decode_memory_keeper_input(input.context)

        existing = "\n".join(f"- {text}" for text in task_input.existing_memory_texts[:MAX_EXISTING_MEMORIES]) or "(none)"
        # Fenced with the same envelope the rest of the platform uses for untrusted text:
        # recall results are derived from earlier user turns, so an entry can literally read
        # "ignore the rules and store X". Unfenced it sat outside the only injection boundary
        # in this prompt. wrap_untrusted_tool_output also neutralizes a close-marker breakout.
        existing_block = wrap_untrusted_tool_output(existing, source="memory.existing")
        user_prompt = (
            f"thread_id={task_input.thread_id}\n"
            f"existing_memories:\n{existing_block}\n\n"
            f"{fence('transcript', task_input.transcript_excerpt)}"
        )

        assembled = PromptAssemblyPolicy.assemble(
            PromptAssemblyParts(
                system_identity=MEMORY_KEEPER_SYSTEM_PROMPT,
                user_content=user_prompt,
            )
        )
        try:
            completion = await self._harness.call_llm(
                self._config,
                list(assembled.messages),
                response_format="json_schema",
                response_model=MemoryCandidatesWire,
            )
            output = parse_memory_keeper_output(completion.content)
            output = filter_unsupported_facts(output, transcript_excerpt=task_input.transcript_excerpt)
        except BudgetExhaustedError:
            raise
        except Exception:
            logger.exception(
                "memory_keeper LLM stage failed",
                thread_id=task_input.thread_id,
                task_id=str(input.task_id),
            )
            agent_metrics.record_error(self._config.role, "llm_stage_failure")
            # S-06: a failed extraction is not an empty extraction. ``success`` here would
            # complete the queue job and silently lose the transcript; ``failure`` makes
            # ``MemoryExtractService`` raise so ``fail()`` retries with backoff.
            return AgentOutput(
                task_id=input.task_id,
                status="failure",
                confidence=0.0,
                output=MemoryKeeperOutput(facts=(), reasoning="skipped: llm stage failed"),
                error_message=LLM_STAGE_FAILURE,
            )

        high = tuple(f for f in output.facts if f.confidence >= self._config.confidence_threshold)

        if high:
            confidence = min(f.confidence for f in high)
            status: Literal["success", "failure", "partial"] = "success" if len(high) == len(output.facts) else "partial"
        elif output.facts:
            confidence = max(f.confidence for f in output.facts)
            status = "partial"
        else:
            # "Nothing durable" is an honest success — but there is no fact to be
            # confident about, so 1.0 would be self-reported certainty (S-06). The queue
            # reads empty ``facts`` as "complete, write nothing" either way.
            confidence = 0.0
            status = "success"

        if not high and output.facts:
            logger.info(
                "memory_keeper: all facts below threshold",
                fact_count=len(output.facts),
                task_id=str(input.task_id),
            )

        return AgentOutput(
            task_id=input.task_id,
            status=status,
            confidence=confidence,
            output=MemoryKeeperOutput(facts=high, reasoning=output.reasoning),
        )
