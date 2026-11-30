# tests/golden/test_rewrite_uses_only_trusted_memory.py

"""Golden: перефразирование запроса строится только на подтверждённом (ADR 0008).

Contextualizer получает durable memory как «подсказки». До этой волны туда попадало всё,
что нашёл recall — включая ``inferred`` факт, который extract *предположил*. Гипотеза
заполняла слот перефразированного запроса и дальше шла по потоку как слова пользователя.

Три факта, видимых вниз по потоку (в самом промпте Contextualizer):

1. подтверждённое обращение по имени (``verified``) доходит до перефразирования — правка
   не отрезала подтверждённые факты вместе с догадками;
2. ``inferred`` догадка в перефразирование не вмешивается, хотя для остальных блоков
   промпта (``hint_texts``) она остаётся;
3. пин треда (scratchpad) — слова пользователя в этом треде, а не факт о нём: он
   участвует в перефразировании без метки trust.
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
from palatium_ai.domain.memory.recall import MemoryHit, MemoryRecallBundle
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from tests.conftest import FakeLLMPort

_PRIOR = "Сводка по аренде офиса в Минске: ставка 12 €/м², индексация 4%."
_VERIFIED_NAME = "Обращайся ко мне по имени Алексей"
_VERIFIED_FACT = "Аренда офиса в Минске согласована на 12 €/м²"
_INFERRED_GUESS = "Возможно, работает в Ромашке"
_PIN = "сравни эти два файла"


def _window() -> DialogTurnWindow:
    return DialogTurnWindow(
        thread_id="th-rewrite-trust",
        turns=(
            DialogTurn(
                id=uuid4(),
                thread_id="th-rewrite-trust",
                role="user",
                content="что по аренде офиса в Минске?",
                seq=0,
                created_at=datetime.now(UTC),
            ),
            DialogTurn(
                id=uuid4(),
                thread_id="th-rewrite-trust",
                role="assistant",
                content=_PRIOR,
                seq=1,
                created_at=datetime.now(UTC),
            ),
        ),
    )


def _recall(*hits: MemoryHit) -> MemoryRecallBundle:
    return MemoryRecallBundle(thread_id="th-rewrite-trust", hits=hits, max_items=8, max_chars=4000)


def _state(user_text: str, recall: MemoryRecallBundle) -> AgentGraphState:
    classification = IntentTaskResult(
        task_id="task-rewrite-trust",
        agent_role="intent_classifier",
        status="success",
        confidence=0.9,
        output=IntentClassifierOutput(
            task_kind="knowledge_request",
            requires_mcp=False,
            grounding="none",
            confidence=0.9,
            reasoning="golden fixture",
        ),
    )
    return AgentGraphState(
        task_id="task-rewrite-trust",
        thread_id="th-rewrite-trust",
        user_text=user_text,
        dialog_window=_window(),
        classification=classification,
        memory_recall=recall,
        prompt_budget=MemoryPromptBudget(),
        use_memory=False,
    )


def _completion(*, rewritten: str, excerpt: str) -> str:
    return json.dumps(
        {
            "rewritten_query": rewritten,
            "continuation_kind": "answer",
            "confidence": 0.9,
            "refers_to_prior": True,
            "prior_assistant_excerpt": excerpt,
            "reasoning": "golden fixture",
        },
        ensure_ascii=False,
    )


async def _prompt_text(state: AgentGraphState, completion: str) -> str:
    """Run the node and return what the model actually saw (all messages flattened)."""
    llm = FakeLLMPort(completion)
    harness = Harness(llm=llm)
    agent = ContextualizerAgent(harness, CONTEXTUALIZER_CONFIG)
    await continuation_node(state, agent, harness)
    assert llm.calls, "Contextualizer must call the LLM for a prior-dependent knowledge ask"
    return "\n".join(str(message.content) for message in llm.calls[0])


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_verified_name_is_available_to_the_rewrite() -> None:
    """Обращение по имени — подтверждённая персона: правка не должна её отрезать."""
    recall = _recall(MemoryHit(text=_VERIFIED_NAME, kind="preference", score=900, trust="verified"))

    prompt = await _prompt_text(
        _state("а что по нему?", recall),
        _completion(rewritten=f"Что известно по аренде офиса в Минске, {_VERIFIED_NAME}?", excerpt=_PRIOR),
    )

    assert _VERIFIED_NAME in prompt


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_an_inferred_guess_does_not_take_part_in_the_rewrite() -> None:
    """Догадка extract не становится запросом пользователя, но остаётся подсказкой промпта."""
    recall = _recall(
        MemoryHit(text=_VERIFIED_FACT, kind="fact", score=900, trust="verified"),
        MemoryHit(text=_INFERRED_GUESS, kind="fact", score=800, trust="inferred"),
    )

    prompt = await _prompt_text(
        _state("а что по нему?", recall),
        _completion(rewritten=f"Что известно по аренде офиса в Минске ({_VERIFIED_FACT})?", excerpt=_PRIOR),
    )

    assert _VERIFIED_FACT in prompt, "verified факт обязан участвовать в перефразировании"
    assert _INFERRED_GUESS not in prompt, "inferred догадка не должна формировать перефразированный запрос"


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_the_inferred_hint_is_still_visible_to_the_other_memory_blocks() -> None:
    """Сужается только rewrite: ``hint_texts`` (Formatter/Researcher) не меняется."""
    recall = _recall(MemoryHit(text=_INFERRED_GUESS, kind="fact", score=800, trust="inferred"))

    assert _INFERRED_GUESS in recall.hint_texts
    assert recall.rewrite_hint_texts == ()


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_thread_pin_reaches_the_rewrite_without_a_trust_stamp() -> None:
    """Пин треда — слова пользователя, а не гипотеза: он участвует в перефразировании."""
    recall = _recall(MemoryHit(text=_PIN, kind="instruction", score=10_000, source="scratchpad"))

    prompt = await _prompt_text(
        _state("и что с ними?", recall),
        _completion(rewritten=f"{_PIN}: что с ними?", excerpt=_PRIOR),
    )

    assert _PIN in prompt


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_an_empty_trusted_view_means_no_hints_at_all() -> None:
    """Ни одного подтверждённого факта и ни одного пина → подсказок в промпте нет."""
    recall = _recall(MemoryHit(text=_INFERRED_GUESS, kind="fact", score=800, trust="inferred"))

    prompt = await _prompt_text(
        _state("а что по нему?", recall),
        _completion(rewritten="Что известно по аренде офиса в Минске?", excerpt=_PRIOR),
    )

    assert _INFERRED_GUESS not in prompt
    assert '"memory_hints": []' in prompt
