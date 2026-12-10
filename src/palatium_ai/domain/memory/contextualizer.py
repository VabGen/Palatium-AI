# src/palatium_ai/domain/memory/contextualizer.py

"""Контракты Contextualizer — rewrite / anaphora после Intent (Intent-first)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from palatium_ai.domain.agents.contracts import TaskResult
from palatium_ai.domain.agents.intent import TaskKind
from palatium_ai.domain.memory.budget import MemoryPromptBudget
from palatium_ai.domain.memory.turns import DialogTurnWindow
from palatium_ai.domain.policies.types import ContinuationKind

__all__ = [
    "ContextualizerInput",
    "ContextualizerOutput",
    "ContextualizerTaskResult",
    "ContinuationKind",
]


class ContextualizerInput(BaseModel):
    """Вход: сырой текст + окно диалога (+ budgeted durable memory)."""

    model_config = {"frozen": True}

    task_id: str
    user_text: str = Field(min_length=1, max_length=32_000)
    dialog_window: DialogTurnWindow
    memory_hints: tuple[str, ...] = ()
    prompt_budget: MemoryPromptBudget = Field(default_factory=MemoryPromptBudget)
    task_kind: TaskKind | None = None
    requires_mcp: bool = False
    candidate_capabilities: tuple[str, ...] = ()
    # This turn carries already-fenced uploads: the referent of "the files/documents"
    # exists outside dialog_history, so a missing-in-history referent is not ambiguity.
    has_attachment_context: bool = False


class ContextualizerOutput(BaseModel):
    """Standalone rewrite + тип продолжения."""

    model_config = {"frozen": True}

    rewritten_query: str = Field(min_length=1, max_length=32_000)
    continuation_kind: ContinuationKind
    confidence: float = Field(ge=0.0, le=1.0)
    refers_to_prior: bool = False
    # Salient dialog snippet the rewrite depends on (user or assistant). Field name kept
    # for checkpoint serde; semantics are dialog-salient, not assistant-only.
    prior_assistant_excerpt: str | None = Field(default=None, max_length=4000)
    reasoning: str = Field(min_length=1, max_length=2000)
    #: Raw model axis, stored as the model said it. Not the same thing as the derived
    #: ``choice_slot_filled`` below: the audit (C11b) found the log field named after this
    #: axis was fed from the derived one, so "why did it not ask again" could not be read.
    slot_filled_by_prior: bool = False
    # True when the slot Intent sees as missing is already filled: a completed HITL
    # pick (deterministic resume) or a prior-bound anaphora resolved from history.
    choice_slot_filled: bool = False
    #: Machine coordinates of a completed HITL pick (step 2 / G2). The pick is carried as
    #: data — the ask text keeps the person's own words and never the card's internal id.
    choice_action_id: str | None = Field(default=None, max_length=120)
    choice_option_kind: str | None = Field(default=None, max_length=40)


class ContextualizerTaskResult(TaskResult):
    """TaskResult Contextualizer."""

    output: ContextualizerOutput | None = None
