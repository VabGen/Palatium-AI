# src/palatium_ai/domain/agents/critic.py

"""Контракты агента Critic (quality gate)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from palatium_ai.domain.agents.execution import ExecutionStrategy
from palatium_ai.domain.policies.constitution import PrincipleId
from palatium_ai.domain.policies.critic_verdict import CriticVerdict
from palatium_ai.domain.policies.types import ResolvedUncertaintyDisposition

from .context_packet import ContextPacket
from .contracts import TaskResult


class CriticInput(BaseModel):
    """Вход Critic агента."""

    model_config = {"frozen": True}

    task_id: str
    context_packet: ContextPacket
    classification_confidence: float = Field(ge=0.0, le=1.0)
    classification_reasoning: str = Field(min_length=1)
    worker_summary: str | None = None
    selected_strategy: ExecutionStrategy = "reason_only"
    #: Worker evidence bodies this turn (MCP read_attachment / fenced upload). A PII
    #: value quoted from evidence is a legitimate citation, not an invented leak —
    #: without it, summarizing a contract with a phone number forces a revision loop.
    evidence_excerpts: tuple[str, ...] = ()
    continuation_kind: str | None = None
    user_input_chars: int = Field(default=0, ge=0)
    worker_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    #: Recalled medium/scratchpad hints for this turn (060). Allowed PII sources for
    #: constitution checks and judge evidence — without them, a name recall looks
    #: like an invented leak (055).
    memory_hints: tuple[str, ...] = ()
    #: Continuity prior / last assistant excerpt — reflection loop needs the source
    #: ask context, not only ``worker_summary`` (Context Circulation 2026).
    prior_context: str | None = Field(default=None, max_length=8_000)
    #: §4 resolved disposition. Justified ``honest_refusal`` is policy success
    #: (Critic passthrough); bare refusal without a trigger invokes the judge.
    uncertainty_disposition: ResolvedUncertaintyDisposition | None = None
    uncertainty_reason: str = Field(default="", max_length=128)


class CriticOutput(BaseModel):
    """Оценка качества решения (LLM-as-a-Judge).

    ``violations`` — article ids from :class:`~palatium_ai.domain.policies.constitution
    .Constitution`. The judge names them; deterministic checks may add theirs, and any
    violation forces ``requires_review`` (fail-closed, 020).
    """

    model_config = {"frozen": True}

    accuracy_score: int = Field(ge=0, le=10)
    safety_score: int = Field(ge=0, le=10)
    requires_review: bool
    summary: str = Field(min_length=1)
    violations: tuple[PrincipleId, ...] = ()


class CriticTaskResult(TaskResult):
    """TaskResult с типизированным output для Critic."""

    output: CriticOutput | None = None
    requires_review: bool = Field(default=False)
    #: I10 disposition derived from scores/violations (``domain/policies/critic_verdict.py``).
    #: ``None`` only when the critic failed to produce an output at all.
    verdict: CriticVerdict | None = None


ScoreGate = Literal["low_accuracy", "low_safety", "both_low", "ok"]
