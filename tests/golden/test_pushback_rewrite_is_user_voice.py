# tests/golden/test_pushback_rewrite_is_user_voice.py

"""D1 golden: после претензии пользователя ход идёт с его словами, а не с извинением.

Трасса 21.11 (`2e63ffef`): «ты вообще понимаешь о чем мы с тобой разговариваем?» →
`rewritten_query` = «Геннадий, прошу прощения за путаницу. Я действительно потерял нить
разговора…». Трасса — это ещё не ответ: Contextualizer отдаёт свой `prior_assistant_excerpt`
дальше, и воркер получает извинение как «предыдущий ответ» (`previous_answer` в пейлоаде
Researcher). Поэтому гейт стоит на узле Continuity и проверяет два факта, видимых вниз по
потоку: эффективный запрос хода — слова пользователя, а `prior_context` — настоящая
предыдущая реплика ассистента, а не извинение, которое модель только что сочинила.
"""

from __future__ import annotations

import json

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from palatium_ai.application.agents.context_enricher import CONTEXTUALIZER_CONFIG, ContextualizerAgent
from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.orchestration.nodes import continuation_node
from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.memory.budget import MemoryPromptBudget
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from tests.conftest import FakeLLMPort

_PUSHBACK = "ты вообще понимаешь о чем мы с тобой разговариваем?"
_PRIOR = "Индексы PostgreSQL начинаются с B-tree и ускоряют выборку по колонке."
_APOLOGY = "Геннадий, прошу прощения за путаницу. Я действительно потерял нить разговора…"


def _window() -> DialogTurnWindow:
    return DialogTurnWindow(
        thread_id="th-d1-golden",
        turns=(
            DialogTurn(
                id=uuid4(),
                thread_id="th-d1-golden",
                role="user",
                content="покажи примеры индексов",
                seq=0,
                created_at=datetime.now(UTC),
            ),
            DialogTurn(
                id=uuid4(),
                thread_id="th-d1-golden",
                role="assistant",
                content=_PRIOR,
                seq=1,
                created_at=datetime.now(UTC),
            ),
        ),
    )


def _apology_completion() -> str:
    """Defect shape: the rewrite is the assistant's answer and names itself the prior."""
    return json.dumps(
        {
            "rewritten_query": _APOLOGY,
            "continuation_kind": "answer",
            "confidence": 0.9,
            "refers_to_prior": True,
            "prior_assistant_excerpt": _APOLOGY,
            "reasoning": "the bot should apologise and confirm it is listening",
        },
        ensure_ascii=False,
    )


def _state() -> AgentGraphState:
    classification = IntentTaskResult(
        task_id="task-d1-golden",
        agent_role="intent_classifier",
        status="success",
        confidence=0.9,
        output=IntentClassifierOutput(
            task_kind="knowledge_request",
            requires_mcp=False,
            grounding="none",
            confidence=0.9,
            reasoning="follow-up question about the prior explanation",
        ),
    )
    return AgentGraphState(
        task_id="task-d1-golden",
        thread_id="th-d1-golden",
        user_text=_PUSHBACK,
        dialog_window=_window(),
        classification=classification,
        prompt_budget=MemoryPromptBudget(),
        use_memory=False,
    )


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_pushback_turn_carries_the_user_ask_and_the_real_prior_answer() -> None:
    harness = Harness(llm=FakeLLMPort(_apology_completion()))
    agent = ContextualizerAgent(harness, CONTEXTUALIZER_CONFIG)

    update = await continuation_node(_state(), agent, harness)

    assert update["effective_user_text"] == _PUSHBACK, "the worker ask is the user's sentence"
    routing = update["routing_intent"]
    assert routing is not None
    assert routing.prior_context is not None
    assert _PRIOR[:20] in routing.prior_context, "the real prior answer is what workers read"
    assert "прошу прощения" not in routing.prior_context, "the assistant's apology is not prior content"

    contextualization = update["contextualization"]
    assert contextualization is not None
    assert contextualization.status == "partial", "the contract refusal is visible, not silent"
    assert contextualization.error is not None
    assert "assistant" in contextualization.error
