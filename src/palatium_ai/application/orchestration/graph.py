# src/palatium_ai/application/orchestration/graph.py

"""LangGraph StateGraph — Intent → Context enricher → Supervisor → Weaver → Worker → Critic → Formatter.

Agent-agnostic by construction (3.2 / OCP): the node roster arrives as `GraphAgents`
(`agent_registry.py`), this module only compiles nodes and declares the topology.

P0.1 latency: Intent classifies raw text first so Contextualizer receives task_kind and
can skip LLM on social/capability. Critic edge skip is narrow (clarify / format_only+
response_formatting); social format_only still enters Critic (see route_after_context).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.orchestration import nodes
from palatium_ai.application.orchestration.agent_registry import GraphAgents, NodeCallable
from palatium_ai.application.orchestration.node_runtime import reset_node_circuits_for_tests
from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.core.types.graph_nodes import (
    NODE_ANALYST,
    NODE_ATTACHMENT_SELECTION,
    NODE_CODER,
    NODE_CONTEXT_ENRICHER_CONTINUATION,
    NODE_CONTEXT_ENRICHER_WEAVING,
    NODE_CRITIC,
    NODE_FORMATTER,
    NODE_IDENTITY_REPLY,
    NODE_INTENT_CLASSIFIER,
    NODE_MEMORY_MUTATION,
    NODE_PARALLEL_WORKERS,
    NODE_QUALITY_REVISION,
    NODE_RESEARCHER,
    NODE_SUPERVISOR,
    GraphNodeId,
)

if TYPE_CHECKING:
    from langgraph.checkpoint.base import BaseCheckpointSaver
    from langgraph.graph.state import CompiledStateGraph

__all__ = ["build_agent_graph", "reset_node_circuits_for_tests"]


def build_agent_graph(
    agents: GraphAgents,
    *,
    harness: Harness | None = None,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
) -> CompiledStateGraph[AgentGraphState]:
    """Собирает StateGraph с checkpointer (thread-scoped working memory).

    Nodes come from the registry (`agents.bindings`); the builder never names an agent,
    so the roster can change without touching this file (3.2). Topology stays here —
    LangGraph needs static edges and conditional paths.
    """
    resolved_harness = harness or Harness()
    graph = StateGraph(AgentGraphState)
    for node, run in agents.bindings(resolved_harness):
        _add_node(graph, node, run)
    _wire_agent_edges(graph)
    saver = checkpointer if checkpointer is not None else MemorySaver()
    return graph.compile(checkpointer=saver)


def _add_node(graph: Any, node: GraphNodeId, run: NodeCallable) -> None:
    """Add one bound node to the graph.

    LangGraph's ``add_node`` overloads cannot bind ``NodeInputT`` for a precisely typed
    node callable (none of them accepts a ``TypedDict`` state), so the call crosses an
    ``Any`` boundary. The registry keeps the strict types; this single helper is the only
    place they are erased — deliberately, not as a blanket ``Any`` on the builder.
    """
    graph.add_node(node, run)


def _agentless_targets(to_node: GraphNodeId) -> dict[GraphNodeId, GraphNodeId]:
    """Possible destinations of an always-run stage: its successor, or the Formatter.

    LangGraph can only draw (and a topology test can only assert) an edge it can name. The
    router of SPEC-007 has two outcomes — the normal next stage, or the terminal writer when
    the turn's budget is gone — so both are declared here instead of leaving the graph with
    an opaque ``route_after_agentless_stage`` and no visible successor.
    """
    return {to_node: to_node, NODE_FORMATTER: NODE_FORMATTER}


def _wire_agent_edges(graph: Any) -> None:
    """Topology (START → … → END) with the Critic→quality_revision→worker loop.

    ``Any`` for the same reason as `_add_node`: LangGraph's conditional-edge overloads
    cannot be satisfied for a ``TypedDict`` state. The node ids themselves stay typed;
    only the graph handle is dynamic.
    """
    graph.add_edge(START, NODE_INTENT_CLASSIFIER)
    # Explicit memory mutations leave the pipeline before retrieval/generation: the
    # gate stages a HITL card (060; no prose "I remembered it"). A mixed ask (question
    # next to the command) continues to the normal pipeline so the question is answered
    # too — see route_after_memory_mutation.
    graph.add_conditional_edges(NODE_INTENT_CLASSIFIER, nodes.route_after_intent)
    # Multi-file turns pass the attachment stage first: selection/map-reduce may end
    # the turn with a file-choice card, otherwise the pipeline continues unchanged.
    graph.add_conditional_edges(NODE_ATTACHMENT_SELECTION, nodes.route_after_attachment_selection)
    graph.add_conditional_edges(NODE_MEMORY_MUTATION, nodes.route_after_memory_mutation)
    # A question about the user is a stored fact, not a pipeline: the node ends the turn.
    graph.add_edge(NODE_IDENTITY_REPLY, END)
    # SPEC-007: these stages always run — unless the turn already lost its budget, in which
    # case walking them would only produce refusals and leave the turn without a writer.
    graph.add_conditional_edges(
        NODE_CONTEXT_ENRICHER_CONTINUATION,
        nodes.route_after_agentless_stage(from_node=NODE_CONTEXT_ENRICHER_CONTINUATION, to_node=NODE_SUPERVISOR),
        _agentless_targets(NODE_SUPERVISOR),
    )
    graph.add_conditional_edges(
        NODE_SUPERVISOR,
        nodes.route_after_agentless_stage(from_node=NODE_SUPERVISOR, to_node=NODE_CONTEXT_ENRICHER_WEAVING),
        _agentless_targets(NODE_CONTEXT_ENRICHER_WEAVING),
    )
    graph.add_conditional_edges(NODE_CONTEXT_ENRICHER_WEAVING, nodes.route_after_context)
    # I2 lives on this edge: a required-grounding answer with no verified quote cannot be
    # polished into an answer by Critic — it goes straight to the deterministic refusal.
    graph.add_conditional_edges(NODE_RESEARCHER, nodes.route_after_worker)
    graph.add_conditional_edges(
        NODE_CODER,
        nodes.route_after_agentless_stage(from_node=NODE_CODER, to_node=NODE_CRITIC, reason="worker_ready"),
        _agentless_targets(NODE_CRITIC),
    )
    graph.add_conditional_edges(
        NODE_ANALYST,
        nodes.route_after_agentless_stage(from_node=NODE_ANALYST, to_node=NODE_CRITIC, reason="worker_ready"),
        _agentless_targets(NODE_CRITIC),
    )
    graph.add_conditional_edges(
        NODE_PARALLEL_WORKERS,
        nodes.route_after_agentless_stage(
            from_node=NODE_PARALLEL_WORKERS,
            to_node=NODE_CRITIC,
            reason="worker_ready",
        ),
        _agentless_targets(NODE_CRITIC),
    )
    graph.add_conditional_edges(NODE_CRITIC, nodes.route_after_critic)
    graph.add_conditional_edges(NODE_QUALITY_REVISION, nodes.route_after_quality_revision)
    graph.add_edge(NODE_FORMATTER, END)
