# tests/golden/test_dialog_summary_keeps_the_transcript.py

"""Golden: a question about the conversation must reach the worker with the conversation.

Live 2026-11-30 (``thread-3553d03a``): «покажи сводку всей истории диалога» over an 11-turn
thread answered «это начало нашей беседы. Предыдущих сообщений в этой ветке диалога нет».
Nobody lied on purpose — the system hid the transcript and then let the Researcher describe it:

1. the Contextualizer read the ask correctly (``format`` + ``refers_to_prior``) and restated it
   as «Составь краткую сводку всех сообщений в текущем диалоге…»;
2. the rewrite-coverage gate rejected that restatement as ask substitution (correct: a model's
   paraphrase must not become the user's ask) and Continuity, together with it, discarded the
   *classification* — ``trust_prior_for_workers=False``;
3. ``build_researcher_input`` read that trust bit as "hide the dialog too", so the worker had
   ``dialog_window=None`` while the store had 11 turns.

The rewritten text must stay out of the ask and the stale excerpt out of ``prior_context`` (055);
neither requires blinding the worker to the conversation the user just pointed at. This golden
pins both halves: the trust axis still silences the prior answer, and the transcript travels as
conversation (roles preserved).
"""

from __future__ import annotations

import json

from datetime import UTC, datetime
from typing import Any, cast
from uuid import uuid4

import pytest

from palatium_ai.application.agents.context_enricher import CONTEXTUALIZER_CONFIG, ContextualizerAgent
from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.orchestration import node_inputs
from palatium_ai.application.orchestration.nodes import continuation_node
from palatium_ai.application.orchestration.snapshot import OrchestrationSnapshot
from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.memory.budget import MemoryPromptBudget
from palatium_ai.domain.memory.turns import DialogRole, DialogTurn, DialogTurnWindow
from tests.conftest import FakeLLMPort

_ASK = "покажи сводку всей истории диалога"
#: What the live Contextualizer produced (2026-11-30), verbatim shape.
_REWRITE = "Составь краткую сводку (summary) всех сообщений в текущем диалоге, включая вопросы пользователя и ответы ассистента."
_FIRST_ASK = "Напиши функцию на Python, которая удаляет дубликаты из списка."
_FIRST_ANSWER = "def unique(items): return sorted(set(items))"
_SECOND_ASK = "Сгенерируй HTML-разметку для простой веб-страницы."
_SECOND_ANSWER = "<html><body><h1>Привет</h1></body></html>"


def _turn(role: DialogRole, content: str, *, seq: int) -> DialogTurn:
    return DialogTurn(
        id=uuid4(),
        thread_id="th-dialog-summary",
        role=role,
        content=content,
        seq=seq,
        created_at=datetime.now(UTC),
    )


def _window() -> DialogTurnWindow:
    return DialogTurnWindow(
        thread_id="th-dialog-summary",
        turns=(
            _turn("user", _FIRST_ASK, seq=0),
            _turn("assistant", _FIRST_ANSWER, seq=1),
            _turn("user", _SECOND_ASK, seq=2),
            _turn("assistant", _SECOND_ANSWER, seq=3),
        ),
        limit=12,
    )


def _completion() -> str:
    """The live answer shape: right classification, paraphrase the coverage gate rejects."""
    return json.dumps(
        {
            "rewritten_query": _REWRITE,
            "continuation_kind": "format",
            "confidence": 0.95,
            "refers_to_prior": True,
            # The model quoted the user's own ask as "prior content": ungrounded, so dropped.
            "prior_assistant_excerpt": _ASK,
            "reasoning": "Пользователь просит сводку предыдущего контекста диалога.",
        },
        ensure_ascii=False,
    )


def _state() -> AgentGraphState:
    classification = IntentTaskResult(
        task_id="task-dialog-summary",
        agent_role="intent_classifier",
        status="success",
        confidence=0.9,
        output=IntentClassifierOutput(
            task_kind="knowledge_request",
            requires_mcp=False,
            grounding="optional",
            confidence=0.9,
            reasoning="summary of the conversation",
        ),
    )
    return AgentGraphState(
        task_id="task-dialog-summary",
        thread_id="th-dialog-summary",
        user_text=_ASK,
        dialog_window=_window(),
        classification=classification,
        prompt_budget=MemoryPromptBudget(),
        use_memory=False,
    )


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_the_summary_ask_reaches_the_worker_with_the_conversation() -> None:
    harness = Harness(llm=FakeLLMPort(_completion()))
    agent = ContextualizerAgent(harness, CONTEXTUALIZER_CONFIG)

    update = await continuation_node(_state(), agent, harness)

    # The rejected paraphrase is visible, not silent (055): the ask stays the user's words.
    contextualization = update["contextualization"]
    assert contextualization is not None
    assert update["effective_user_text"] == _ASK
    assert contextualization.status == "partial", "a rewrite that replaced the ask must be reported"

    routing = update["routing_intent"]
    assert routing is not None
    assert routing.trust_prior_for_workers is False, "the trust axis is unchanged"
    assert routing.prior_context is None, "the model's own excerpt is not prior evidence"

    # The half this golden adds: the conversation itself is not hidden from the worker.
    state = cast("AgentGraphState", {**_state(), **cast("dict[str, Any]", update)})
    task_input = node_inputs.build_researcher_input(OrchestrationSnapshot.from_state(state), state)

    assert task_input.dialog_withheld is False
    assert task_input.dialog_window is not None, "the user asked about the transcript: it must be there"
    assert [turn.content for turn in task_input.dialog_window.turns] == [
        _FIRST_ASK,
        _FIRST_ANSWER,
        _SECOND_ASK,
        _SECOND_ANSWER,
    ]
    assert task_input.prior_context is None, "conversation is not a stale 'previous answer'"
