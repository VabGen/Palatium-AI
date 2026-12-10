# scripts/scenario_stack.py

"""Real in-process stack for scenario turns.

"Real" means: the production graph, the production agents, the production Formatter and
a real LiteLLM gateway client. Only *storage* is swapped for in-memory ports, because a
scenario must run on a laptop without Postgres/Redis while still exercising the same
orchestration the API runs.

Deliberately not a second composition root: agents are built from the same
``*_CONFIG`` constants and the same ``Harness`` the API wires, so a config drift shows up
here on the next run instead of hiding in a parallel wiring.

What is intentionally missing: no response cache (a cached turn would fake TTFT), no MCP
servers (a tool call fails loudly rather than inventing a result), no attachments (a
scenario may not carry a document).
"""

from __future__ import annotations

import os
import secrets

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

import litellm

from langgraph.checkpoint.memory import MemorySaver
from scenario_ports import CallLedger, FaultLLMPort, FaultRule, TimedLLMPort

from palatium_ai.application.agents.analyst import ANALYST_CONFIG, AnalystAgent
from palatium_ai.application.agents.coder import CODER_CONFIG, CoderAgent
from palatium_ai.application.agents.context_enricher import (
    CONTEXT_WEAVER_CONFIG,
    CONTEXTUALIZER_CONFIG,
    ContextualizerAgent,
    ContextWeaverAgent,
)
from palatium_ai.application.agents.critic import CRITIC_CONFIG, CriticAgent
from palatium_ai.application.agents.formatter import (
    FormatterAgent,
    config as formatter_config,
)
from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.agents.intent_classifier import INTENT_CLASSIFIER_CONFIG, IntentClassifierAgent
from palatium_ai.application.agents.researcher import RESEARCHER_CONFIG, ResearcherAgent
from palatium_ai.application.agents.supervisor import SUPERVISOR_CONFIG, SupervisorAgent
from palatium_ai.application.orchestration.agent_registry import GraphAgents
from palatium_ai.application.orchestration.graph import build_agent_graph
from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.application.services.hitl_service import HitlService
from palatium_ai.application.services.intent_service import IntentService
from palatium_ai.application.services.memory_forget_service import MemoryForgetService
from palatium_ai.application.services.memory_mutation import MemoryMutationGate
from palatium_ai.application.services.memory_save_service import MemorySaveService
from palatium_ai.application.services.response_cache_service import ResponseCacheService
from palatium_ai.application.services.session_scratchpad import SessionScratchpadService
from palatium_ai.core.config.settings import Settings
from palatium_ai.core.finops.pricing import register_tier_costs
from palatium_ai.core.logging.setup import setup_logging
from palatium_ai.domain.agents.agent_config import AgentConfig
from palatium_ai.domain.memory.namespaces import user_namespace
from palatium_ai.domain.memory.profile_facts import ProfileSlot, profile_entry_key
from palatium_ai.domain.memory.replay import ReplayPlan, plan_turn_replay
from palatium_ai.domain.memory.turns import DialogRole, DialogTurn, DialogTurnWindow
from palatium_ai.domain.ports.mcp import MCPRegistryPort
from palatium_ai.domain.ports.turn_state import TurnStateVersionConflictError
from palatium_ai.domain.sessions.models import SessionRecord
from palatium_ai.infrastructure.hitl.memory_store import InMemoryHitlCardStore
from palatium_ai.infrastructure.llm.factory import LLMClientFactory
from palatium_ai.infrastructure.memory.checkpoint_serde import build_checkpoint_serde
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort

if TYPE_CHECKING:
    from langgraph.checkpoint.base import BaseCheckpointSaver
    from langgraph.graph.state import CompiledStateGraph

    from palatium_ai.application.services.session_service import SessionService
    from palatium_ai.domain.hitl.ports import HitlCardStore
    from palatium_ai.domain.mcp.models import MCPToolCall, MCPToolDescriptor, MCPToolResult, MCPToolSummary
    from palatium_ai.domain.ports.llm import LLMPort

__all__ = [
    "InMemoryDialogTurnStore",
    "InMemorySessionService",
    "OfflineMcpRegistry",
    "ScenarioLLMFactory",
    "ScenarioStack",
    "build_scenario_stack",
    "configure_logging",
    "load_env_file",
    "seed_profile",
]

#: HITL signing secret for the in-memory card store. Not a credential and not a fixed
#: value: it is generated per process, and no card ever leaves this process, so nothing
#: signed with it can be replayed elsewhere.
_SCENARIO_HITL_SECRET = secrets.token_urlsafe(32)


@dataclass(frozen=True, slots=True)
class ScenarioStack:
    """Everything one scenario run needs, built once per run."""

    settings: Settings
    graph: CompiledStateGraph[AgentGraphState]
    service: IntentService
    memory: InMemoryMemoryPort
    dialog: InMemoryDialogTurnStore
    ledger: CallLedger
    sessions: InMemorySessionService
    user_id: str
    org_id: str | None
    #: Runner-only: the store the graph minted its HITL cards into, so a harness can
    #: count approvals a write tool actually obtained instead of inferring them.
    hitl_cards: HitlCardStore | None = None


class ScenarioLLMFactory(LLMClientFactory):
    """Production factory + per-call timing + optional (runner-only) fault rules.

    Subclasses the real factory instead of wrapping it, so ``Harness(llm_factory=…)``
    keeps its declared type and every tier/fallback decision stays production code.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        ledger: CallLedger,
        faults: tuple[FaultRule, ...] = (),
        allow_faults: bool = False,
    ) -> None:
        super().__init__(settings)
        self._ledger = ledger
        self._faults = faults
        self._allow_faults = allow_faults and bool(faults)

    def get_client_for_agent(self, agent_config: AgentConfig) -> LLMPort:
        inner = super().get_client_for_agent(agent_config)
        port: LLMPort = inner
        if self._allow_faults:
            port = FaultLLMPort(port, self._faults, role=agent_config.role, allow_injection=True)
        return TimedLLMPort(port, self._ledger, role=agent_config.role)


class InMemorySessionService:
    """``sessions`` row per thread, including the versioned ``turn_state`` CAS.

    Mirrors the two behaviours ``IntentService`` depends on: ownership (``user_id``) and
    optimistic versioning of the stored turn state. A fake that skipped the CAS would
    hide a lost-update bug the Postgres adapter is built to prevent.
    """

    def __init__(self) -> None:
        self._rows: dict[str, SessionRecord] = {}

    async def get_session(self, *, thread_id: str) -> SessionRecord | None:
        return self._rows.get(thread_id)

    async def assert_thread_access(
        self,
        *,
        thread_id: str,
        user_id: str | None = None,
        is_admin: bool = False,
        allow_missing: bool = True,
    ) -> None:
        row = self._rows.get(thread_id)
        if row is None:
            if allow_missing:
                return
            msg = f"session {thread_id!r} is missing"
            raise LookupError(msg)
        if is_admin or row.user_id is None or user_id is None:
            return
        if row.user_id != user_id:
            msg = f"user {user_id!r} has no access to thread {thread_id!r}"
            raise PermissionError(msg)

    async def touch_session(
        self,
        *,
        thread_id: str,
        user_id: str | None = None,
        title: str | None = None,
        context_patch: dict[str, object] | None = None,
        status: str = "active",
        expected_turn_state_version: int | None = None,
    ) -> SessionRecord:
        existing = self._rows.get(thread_id)
        context = dict(existing.context) if existing is not None else {}
        if expected_turn_state_version is not None:
            stored = context.get("turn_state")
            stored_version = int(stored.get("version", 0)) if isinstance(stored, dict) else 0
            if stored_version != expected_turn_state_version:
                msg = (
                    f"turn state for thread {thread_id!r} moved: expected {expected_turn_state_version}, stored {stored_version}"
                )
                raise TurnStateVersionConflictError(msg)
        if context_patch:
            context.update(context_patch)
        now = datetime.now(UTC)
        row = SessionRecord(
            id=existing.id if existing is not None else uuid4(),
            thread_id=thread_id,
            user_id=user_id or (existing.user_id if existing is not None else None),
            status=status,
            title=title or (existing.title if existing is not None else None),
            context=context,
            created_at=existing.created_at if existing is not None else now,
            updated_at=now,
        )
        self._rows[thread_id] = row
        return row


class InMemoryDialogTurnStore:
    """Ordered transcript per thread (same window semantics as the Postgres store)."""

    def __init__(self) -> None:
        self._turns: dict[str, list[DialogTurn]] = {}

    async def append_turn(
        self,
        *,
        thread_id: str,
        role: DialogRole,
        content: str,
        task_id: str | None = None,
        payload: dict[str, object] | None = None,
    ) -> DialogTurn:
        turns = self._turns.setdefault(thread_id, [])
        turn = DialogTurn(
            id=uuid4(),
            thread_id=thread_id,
            role=role,
            content=content,
            payload=payload,
            task_id=task_id,
            seq=len(turns),
            created_at=datetime.now(UTC),
        )
        turns.append(turn)
        return turn

    async def list_recent_turns(self, *, thread_id: str, limit: int = 12) -> DialogTurnWindow:
        turns = self._turns.get(thread_id, [])
        return DialogTurnWindow(thread_id=thread_id, turns=tuple(turns[-limit:]), limit=limit)

    async def truncate_keeping(self, *, thread_id: str, keep: int) -> int:
        turns = self._turns.get(thread_id, [])
        removed = max(0, len(turns) - keep)
        self._turns[thread_id] = turns[:keep]
        return removed

    async def claim_turn_replay(
        self,
        *,
        thread_id: str,
        task_id: str,
        content: str,
        payload: dict[str, object] | None = None,
    ) -> ReplayPlan:
        """Same plan, same two writes as the Postgres store (delete by id, one append)."""
        turns = self._turns.get(thread_id, [])
        plan = plan_turn_replay(tuple(turns), task_id=task_id)
        doomed = set(plan.delete_ids)
        if doomed:
            self._turns[thread_id] = [turn for turn in turns if turn.id not in doomed]
        if plan.append_user:
            await self.append_turn(thread_id=thread_id, role="user", content=content, task_id=task_id, payload=payload)
        return plan


class OfflineMcpRegistry:
    """Fail-closed registry: no servers, no tools, and a call is an error, not a guess."""

    def list_servers(self) -> list[str]:
        return []

    async def list_tools(self, server_name: str) -> list[MCPToolDescriptor]:
        _ = server_name
        return []

    async def list_tool_summaries(self, server_name: str) -> list[MCPToolSummary]:
        _ = server_name
        return []

    async def get_tool(self, server_name: str, tool_name: str) -> MCPToolDescriptor | None:
        _ = server_name, tool_name
        return None

    async def call_tool(
        self,
        server_name: str,
        tool_call: MCPToolCall,
        *,
        allow_unpinned: bool = False,
    ) -> MCPToolResult:
        _ = allow_unpinned
        msg = (
            f"scenario stack has no MCP servers: refusing {tool_call.name!r} on {server_name!r} "
            "(a synthetic run may not invent a tool result)"
        )
        raise RuntimeError(msg)


def _parse_env_value(raw: str) -> str:
    """Read one dotenv value: quoted span first, then an inline ``# comment``.

    ``env/.env`` documents most switches inline (``KEY=false   # CMD4 ...``) and compose
    strips that comment when it builds the container environment. A naive ``split("=")``
    keeps it, which pydantic then rejects with ``bool_parsing`` — the loop must strip the
    comment the same way compose does, and must not touch a ``#`` inside a quoted value.
    """
    value = raw.strip()
    if value[:1] in {'"', "'"}:
        quote = value[0]
        end = value.find(quote, 1)
        if end != -1:
            return value[1:end]
        return value[1:]
    for index, char in enumerate(value):
        if char == "#" and (index == 0 or value[index - 1].isspace()):
            return value[:index].rstrip()
    return value


def load_env_file(path: Path) -> list[str]:
    """Load ``KEY=VALUE`` pairs into ``os.environ``; returns the *names* only.

    Same contract as the compose ``env_file``: the process environment wins, the file
    fills the gaps. Values are never returned or logged — a scenario report must not be
    able to print a key by accident.
    """
    if not path.is_file():
        msg = f"env file not found: {path}"
        raise FileNotFoundError(msg)
    loaded: list[str] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line.removeprefix("export ").strip()
        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or not key:
            continue
        if key in os.environ:
            continue
        os.environ[key] = _parse_env_value(value)
        loaded.append(key)
    return loaded


def pin_tier_model(model: str | None) -> str | None:
    """Point every AgentConfig tier at ``model`` **inside this process**, for a control run.

    ``env/.env`` binds each tier to a gateway alias (``tier-small``, ``tier-frontier``).
    A control run that needs the strong tier must not export ``LLM_TIER_*`` into the
    parent shell: a stale export leaked into ``test_llm_tier_binding_empty`` and made the
    test fail for a reason unrelated to the code (P9 6.1 owner decision 5). Returns the
    pinned model, or ``None`` when no override was requested.
    """
    if not model:
        return None
    for tier in TIER_ENV_TIERS:
        os.environ[f"LLM_TIER_{tier}_MODEL"] = model
    return model


#: Tiers ``LLMConfig`` resolves against (mirror of ``LLM_TIER_<TIER>_MODEL`` aliases).
TIER_ENV_TIERS = ("NANO", "SMALL", "MID", "FRONTIER", "DEEP_REASONING")


async def seed_profile(memory: InMemoryMemoryPort, *, user_id: str, facts: dict[str, str]) -> None:
    """Write the scenario's facts as *verified* profile rows (I8: facts, not persona)."""
    namespace = user_namespace(user_id)
    for slot, raw_value in facts.items():
        text = raw_value.strip()
        if not text:
            msg = f"profile slot {slot!r} is blank"
            raise ValueError(msg)
        await memory.put(
            namespace=namespace,
            key=profile_entry_key(cast("ProfileSlot", slot)),
            value={
                "text": text,
                "value": text,
                "kind": "fact",
                "user_id": user_id,
                "trust": "verified",
                # ADR 0008 §2: only a user-confirmed origin may carry verified trust.
                "origin": "user_hitl",
                "profile_slot": slot,
            },
        )


async def build_scenario_stack(
    settings: Settings,
    *,
    ledger: CallLedger,
    user_id: str,
    org_id: str | None = None,
    profile: dict[str, str] | None = None,
    faults: tuple[FaultRule, ...] = (),
    allow_faults: bool = False,
    checkpointer: BaseCheckpointSaver[str] | None = None,
    mcp_registry: MCPRegistryPort | None = None,
    attachment_service: object | None = None,
    llm_factory: ScenarioLLMFactory | None = None,
    hitl_store: HitlCardStore | None = None,
) -> ScenarioStack:
    """Assemble the real graph + real LLM clients over in-memory stores.

    Optional ``mcp_registry`` / ``attachment_service`` / ``llm_factory`` are runner-only
    seams (Agent-N live harness): product nodes stay identical; only externals swap.
    """
    # LiteLLM prints "Provider List: ..." to stdout on every unresolved provider lookup,
    # which would interleave with the dialogue the runner exists to show. Runner-only
    # cosmetic switch: it changes no request, no route and no answer.
    litellm.suppress_debug_info = True
    # The gateway answers with the bare alias (``tier-small``), so a cost lookup has no
    # price row and every hop logs ``llm.cost.compute_failed``. Registration here — and
    # only here — is the stub card the runner bills against; it is an estimate, not an
    # invoice (``cost_source="local_card"`` in the report).
    register_tier_costs()
    factory = llm_factory or ScenarioLLMFactory(settings, ledger=ledger, faults=faults, allow_faults=allow_faults)
    harness = Harness(llm_factory=factory)
    registry = mcp_registry if mcp_registry is not None else OfflineMcpRegistry()

    memory = InMemoryMemoryPort()
    dialog = InMemoryDialogTurnStore()
    sessions = InMemorySessionService()
    scratchpad = SessionScratchpadService(memory)
    cards = hitl_store if hitl_store is not None else InMemoryHitlCardStore()
    hitl = HitlService(cards, signing_secret=_SCENARIO_HITL_SECRET)

    gate = MemoryMutationGate(
        save_service=MemorySaveService(hitl_service=hitl, mcp_registry=registry, scratchpad=scratchpad),
        forget_service=MemoryForgetService(
            hitl_service=hitl,
            mcp_registry=registry,
            memory_port=memory,
            scratchpad=scratchpad,
        ),
        memory_port=memory,
    )

    agents = GraphAgents(
        intent_agent=IntentClassifierAgent(harness, INTENT_CLASSIFIER_CONFIG),
        supervisor_agent=SupervisorAgent(harness, SUPERVISOR_CONFIG),
        researcher_agent=ResearcherAgent(
            harness,
            RESEARCHER_CONFIG,
            llm=factory.get_client_for_agent(RESEARCHER_CONFIG),
            mcp_registry=registry,
            # ADR 0033 (P5): same flag the API reads, so the H/N live arms measure the
            # product's code path rather than a harness-only branch.
            bounded_tool_selection=settings.orchestration.bounded_tool_selection,
        ),
        critic_agent=CriticAgent(harness, CRITIC_CONFIG),
        formatter_agent=FormatterAgent(harness, formatter_config.FORMATTER_CONFIG),
        coder_agent=CoderAgent(harness, CODER_CONFIG),
        analyst_agent=AnalystAgent(harness, ANALYST_CONFIG),
        continuation_agent=ContextualizerAgent(harness, CONTEXTUALIZER_CONFIG),
        weaving_agent=ContextWeaverAgent(harness, CONTEXT_WEAVER_CONFIG, mcp_registry=registry),
        memory_mutation_gate=gate,
    )
    graph = build_agent_graph(
        agents,
        harness=harness,
        checkpointer=checkpointer or _memory_checkpointer(),
    )

    service = IntentService(
        graph,
        # Scenario adapters, not product services: this cast is the single seam where an
        # in-memory implementation stands in for the concrete production type.
        session_service=cast("SessionService", sessions),
        hitl_service=hitl,
        memory_port=memory,
        dialog_turn_store=dialog,
        attachment_service=cast("Any", attachment_service) if attachment_service is not None else None,
        # A cached turn would replay a stored answer and fake both TTFT and cost.
        response_cache=ResponseCacheService(None, enabled=False),
        # Same two-key rollout the API reads (ANSWER_WRITER_MODE / FORMATTER_ROLLOUT_PCT).
        formatter_mode=settings.formatter.formatter_mode,
        formatter_rollout_pct=settings.formatter.formatter_rollout_pct,
    )

    if profile:
        await seed_profile(memory, user_id=user_id, facts=profile)

    return ScenarioStack(
        settings=settings,
        graph=graph,
        service=service,
        memory=memory,
        dialog=dialog,
        ledger=ledger,
        sessions=sessions,
        user_id=user_id,
        org_id=org_id,
        hitl_cards=cards,
    )


def configure_logging(settings: Settings) -> None:
    """Install the product logging chain — the hop parser reads its rendered records."""
    setup_logging(settings)


def _memory_checkpointer() -> BaseCheckpointSaver[str]:
    return MemorySaver(serde=build_checkpoint_serde())
