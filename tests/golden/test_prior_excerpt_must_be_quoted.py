"""C9 golden: писатель получает цитату диалога, а не пересказ модели.

Аудит 22.11: `prior_assistant_excerpt` — единственная ветка prior, которую не видел
структурный гейт rewrite. Модель могла не цитировать диалог, а сочинить его пересказ, и
этот пересказ уходил писателю как `prior_context` / `previous_answer`.

Ниже два факта на настоящем ходе (`continuation_node` с fake LLM):

1. пересказ не становится prior: `routing_intent.prior_context` — реальная реплика
   ассистента из окна, а событие `contextualizer.excerpt_ungrounded` считает случай;
2. дословная цитата проходит без изменений и без warning — гейт не сужает законный путь.
"""

from __future__ import annotations

import json

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from palatium_ai.application.agents.context_enricher import CONTEXTUALIZER_CONFIG, ContextualizerAgent
from palatium_ai.application.agents.context_enricher.continuation import parsing as continuation_parsing
from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.orchestration.nodes import continuation_node
from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.memory.budget import MemoryPromptBudget
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from tests.conftest import FakeLLMPort

_PRIOR = "Завершение встречи — 15:15, бюджет согласуют после перерыва."
_PARAPHRASE = "Совещание подходит к концу, бюджет ещё не утверждён."
_FOLLOW_UP = "а когда перерыв?"
_QUOTE = "бюджет согласуют после перерыва"


class _SpyLogger:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def info(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))

    def warning(self, event: str, **fields: Any) -> None:
        self.events.append((f"WARNING:{event}", fields))

    def debug(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))

    def exception(self, event: str, **fields: Any) -> None:
        self.events.append((f"EXCEPTION:{event}", fields))


def _window() -> DialogTurnWindow:
    return DialogTurnWindow(
        thread_id="th-c9-golden",
        turns=(
            DialogTurn(
                id=uuid4(),
                thread_id="th-c9-golden",
                role="user",
                content="когда закончится встреча?",
                seq=0,
                created_at=datetime.now(UTC),
            ),
            DialogTurn(
                id=uuid4(),
                thread_id="th-c9-golden",
                role="assistant",
                content=_PRIOR,
                seq=1,
                created_at=datetime.now(UTC),
            ),
        ),
    )


def _completion(excerpt: str) -> str:
    return json.dumps(
        {
            "rewritten_query": "когда перерыв после встречи?",
            "continuation_kind": "answer",
            "confidence": 0.9,
            "refers_to_prior": True,
            "prior_assistant_excerpt": excerpt,
            "reasoning": "C9 fixture",
        },
        ensure_ascii=False,
    )


def _state() -> AgentGraphState:
    classification = IntentTaskResult(
        task_id="task-c9-golden",
        agent_role="intent_classifier",
        status="success",
        confidence=0.9,
        output=IntentClassifierOutput(
            task_kind="knowledge_request",
            requires_mcp=False,
            grounding="none",
            confidence=0.9,
            reasoning="C9 fixture",
        ),
    )
    return AgentGraphState(
        task_id="task-c9-golden",
        thread_id="th-c9-golden",
        user_text=_FOLLOW_UP,
        dialog_window=_window(),
        classification=classification,
        prompt_budget=MemoryPromptBudget(),
        use_memory=False,
    )


async def _run(completion: str) -> dict[str, Any]:
    harness = Harness(llm=FakeLLMPort(completion))
    agent = ContextualizerAgent(harness, CONTEXTUALIZER_CONFIG)
    return await continuation_node(_state(), agent, harness)


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_paraphrased_excerpt_never_becomes_the_prior(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = _SpyLogger()
    # Drop happens in continuation parsing before nodes see the output.
    monkeypatch.setattr(continuation_parsing, "logger", spy)
    before = agent_metrics.error_count("context_enricher", "prior_excerpt_not_verbatim")

    update = await _run(_completion(_PARAPHRASE))

    routing = update["routing_intent"]
    assert routing.prior_context == _PRIOR, "prior — реплика диалога, а не пересказ модели"
    assert _PARAPHRASE not in (routing.prior_context or "")

    warnings = [fields for event, fields in spy.events if event == "WARNING:contextualizer.excerpt_ungrounded"]
    assert warnings, "необоснованный excerpt виден в логе, а не проглатывается"
    assert warnings[-1]["excerpt_chars"] == len(_PARAPHRASE)
    assert _PARAPHRASE not in json.dumps(warnings[-1], ensure_ascii=False, default=str), "020: без текста"
    assert agent_metrics.error_count("context_enricher", "prior_excerpt_not_verbatim") == before + 1


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_verbatim_quote_passes_through(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = _SpyLogger()
    monkeypatch.setattr(continuation_parsing, "logger", spy)
    before = agent_metrics.error_count("context_enricher", "prior_excerpt_not_verbatim")

    update = await _run(_completion(_QUOTE))

    assert update["routing_intent"].prior_context == _QUOTE
    warnings = [fields for event, fields in spy.events if event == "WARNING:contextualizer.excerpt_ungrounded"]
    assert warnings == []
    assert agent_metrics.error_count("context_enricher", "prior_excerpt_not_verbatim") == before
