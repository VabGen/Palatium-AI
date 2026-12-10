# src/palatium_ai/application/agents/context_enricher/weaving/agent.py

"""Weaving phase — BaseAgent (post-supervisor context packet + execution plan, 055)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from palatium_ai.application.agents.context_enricher.weaving.config import PLANNED_CONFIDENCE
from palatium_ai.application.agents.context_enricher.weaving.parsing import decode_context_weaver_input
from palatium_ai.application.agents.context_enricher.weaving.planning import build_context_summary
from palatium_ai.application.services.execution_planner import ExecutionPlanner
from palatium_ai.application.services.mcp_capabilities import MCPCapabilityIndex
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.observability.tracing import traceable
from palatium_ai.domain.agents.base import BaseAgent
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.context_weaver import ContextWeaverOutput
from palatium_ai.domain.agents.messages import AgentInput, AgentOutput
from palatium_ai.domain.ports.harness import HarnessPort

if TYPE_CHECKING:
    from palatium_ai.domain.agents.agent_config import AgentConfig
    from palatium_ai.domain.ports.connector_access import ConnectorToolAccessPort
    from palatium_ai.domain.ports.mcp import MCPRegistryPort

logger = get_logger(__name__)


class ContextWeaverAgent(BaseAgent):
    """Builds context packet and execution plan before worker execution."""

    def __init__(
        self,
        harness: HarnessPort,
        config: AgentConfig,
        mcp_registry: MCPRegistryPort | None = None,
        *,
        capability_index: MCPCapabilityIndex | None = None,
        connector_access: ConnectorToolAccessPort | None = None,
    ) -> None:
        super().__init__(harness, config)
        if capability_index is not None:
            self._capability_index: MCPCapabilityIndex | None = capability_index
        elif mcp_registry is not None:
            self._capability_index = MCPCapabilityIndex(mcp_registry)
        else:
            self._capability_index = None
        self._execution_planner = ExecutionPlanner(self._capability_index, connector_access)

    @property
    def config(self) -> AgentConfig:
        return self._config

    def get_required_context_keys(self) -> list[str]:
        return [
            "task_kind",
            "route",
            "route_plan",
            "requires_mcp",
            "candidate_capabilities_json",
            "grounding",
            "grounding_reason",
            "has_attachment_context",
            "has_trusted_prior",
            "file_reference",
            "attachment_scope",
        ]

    def get_available_tools(self) -> list[str]:
        return []

    async def verify(self, output: AgentOutput) -> bool:
        """Rule-based plan gate — success must carry strategy + at least one step."""
        if not isinstance(output.output, ContextWeaverOutput):
            return False
        if output.status == "failure":
            return True
        bundle = output.output.execution_bundle
        return bool(bundle.selected_strategy) and bool(bundle.steps)

    @traceable(name="context_enricher.weaving.run")
    async def run(self, input: AgentInput) -> AgentOutput:
        agent_metrics.record_node_execution(self._config.role, "weaving")
        task_input = decode_context_weaver_input(input.context, instruction=input.instruction)

        try:
            execution_bundle = await self._execution_planner.build(task_input)
        except Exception:
            logger.exception("execution planner failed", task_id=str(input.task_id))
            agent_metrics.record_error(self._config.role, "weaving_planner_failure")
            return AgentOutput(
                task_id=input.task_id,
                status="failure",
                confidence=0.0,
                output=_empty_weaver_output(),
                error_message="execution plan could not be built",
            )

        if not execution_bundle.steps:
            logger.error("execution planner returned empty steps", task_id=str(input.task_id))
            agent_metrics.record_error(self._config.role, "weaving_empty_plan")
            return AgentOutput(
                task_id=input.task_id,
                status="failure",
                confidence=0.0,
                output=_empty_weaver_output(),
                error_message="execution plan has no steps",
            )

        execution_plan = execution_bundle.steps[0]
        from palatium_ai.domain.policies.answer_source_chrome import AnswerSourceChromePolicy

        chrome = AnswerSourceChromePolicy.resolve(
            answer_source=task_input.answer_source,
            attachment_scope=task_input.attachment_scope,
        )
        if not AnswerSourceChromePolicy.plan_honors_multi(
            multi_file_compare=chrome.multi_file_compare,
            attachment_scope=task_input.attachment_scope,
            tool_name=execution_plan.tool_name,
        ):
            # P2: chrome multi_file is status — mismatch must be visible, not silent.
            logger.warning(
                "weaver.chrome_multi_plan_mismatch",
                task_id=task_input.task_id,
                answer_source=task_input.answer_source,
                attachment_scope=task_input.attachment_scope,
                plan_tool=execution_plan.tool_name,
            )
            agent_metrics.record_error(self._config.role, "chrome_multi_plan_mismatch")
        context_summary = build_context_summary(task_input, execution_bundle.selected_strategy)
        context_packet = ContextPacket(
            task_id=task_input.task_id,
            user_text=task_input.user_text,
            task_kind=task_input.task_kind,
            route=task_input.route,
            route_plan=task_input.route_plan,
            requires_mcp=task_input.requires_mcp,
            candidate_capabilities=task_input.candidate_capabilities,
            grounding=task_input.grounding,
            grounding_reason=task_input.grounding_reason,
            response_shape=task_input.response_shape,
            execution_plan=execution_plan,
            context_summary=context_summary,
            attachment_scope=task_input.attachment_scope,
            answer_source=task_input.answer_source,
            composer_mode=task_input.composer_mode,
            uncertainty_disposition=task_input.uncertainty_disposition,
            uncertainty_reason=task_input.uncertainty_reason,
        )
        output = ContextWeaverOutput(
            context_packet=context_packet,
            execution_bundle=execution_bundle,
            available_capabilities=task_input.candidate_capabilities,
        )

        # The plan is a deterministic function of routing; strategy="clarify" is a
        # decision already made upstream (ClarificationGatePolicy), not weaving doubt.
        return AgentOutput(
            task_id=input.task_id,
            status="success",
            confidence=PLANNED_CONFIDENCE,
            output=output,
        )


def _empty_weaver_output() -> ContextWeaverOutput:
    from palatium_ai.domain.mcp.models import ExecutionPlanBundle, ToolExecutionPlan

    placeholder_plan = ToolExecutionPlan(
        strategy="reason_only",
        requires_tool_call=False,
        rationale="placeholder",
        reason_only_cause="context_sufficient",
    )
    packet = ContextPacket(
        task_id="placeholder",
        user_text="placeholder",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="n/a",
        requires_mcp=False,
        candidate_capabilities=(),
        execution_plan=placeholder_plan,
        context_summary="n/a",
    )
    return ContextWeaverOutput(
        context_packet=packet,
        execution_bundle=ExecutionPlanBundle(
            selected_strategy="reason_only",
            requires_tool_call=False,
            steps=(placeholder_plan,),
        ),
        available_capabilities=(),
    )
