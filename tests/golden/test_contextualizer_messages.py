"""Golden: Contextualizer получает диалог репликами (SPEC-003 §5, I4/I5).

Предмет — состав и роли сообщений, а не качество прозы: LLM заменён фейком.
Фиксируется переход последнего агента с текстового блока ``dialog_history``
(``DialogTurnWindow.as_prompt_block``) на ``PromptAssemblyParts.dialog_messages``:

* каждая реплика приходит со своей ролью, а не строкой ``user: …`` в JSON;
* подсказки памяти не выдаются за слова пользователя (I4);
* ни одна реплика не обрезана посреди текста (I5);
* служебный протокол ``<<<…>>>`` не доходит до модели (I4).
"""

from __future__ import annotations

import json

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from palatium_ai.application.agents.context_enricher import CONTEXTUALIZER_CONFIG, ContextualizerAgent
from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.orchestration.agent_bridge import contextualizer_to_agent_input
from palatium_ai.domain.memory.contextualizer import ContextualizerInput
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from tests.conftest import FakeLLMPort

_LONG_ASK = "Вот обращение гражданина Иванова И.И., разбери его. " + "Требование изложено подробно. " * 120
_HINT = "Пользователя зовут Геннадий"


def _turn(role: str, content: str, *, seq: int) -> DialogTurn:
    return DialogTurn(
        id=uuid4(),
        thread_id="th-golden",
        role=role,  # type: ignore[arg-type]
        content=content,
        seq=seq,
        created_at=datetime.now(UTC),
    )


def _window() -> DialogTurnWindow:
    return DialogTurnWindow(
        thread_id="th-golden",
        turns=(
            _turn("user", _LONG_ASK, seq=0),
            _turn("assistant", "Обращение принято: прошу предоставить справку.", seq=1),
            _turn("user", "Клиент — ORION-7", seq=2),
            _turn("user", "Стоп, ошибся, клиент — VEGA-9", seq=3),
            _turn("user", "<<<HITL_CHOICE_RESUME kind=clarify action_id=choice_1>>>", seq=4),
            _turn("user", "сделай таблицей", seq=5),
        ),
        limit=12,
    )


async def _assembled_messages() -> list[object]:
    llm = FakeLLMPort(
        """{
          "rewritten_query": "Сделай таблицу по обращению Иванова И.И.",
          "continuation_kind": "format",
          "confidence": 0.9,
          "refers_to_prior": true,
          "prior_assistant_excerpt": "Обращение принято: прошу предоставить справку.",
          "reasoning": "format over prior answer"
        }"""
    )
    agent_input = contextualizer_to_agent_input(
        ContextualizerInput(
            task_id="t-golden",
            user_text="сделай таблицей",
            dialog_window=_window(),
            task_kind="response_formatting",
            memory_hints=(_HINT,),
        ),
        trace_id="trace-golden",
        thread_id="th-golden",
    )
    harness = Harness(llm=llm)
    await harness.execute_with_guardrails(ContextualizerAgent(harness, CONTEXTUALIZER_CONFIG), agent_input)
    assert llm.calls, "format-запрос поверх прошлого ответа обязан спросить LLM"
    return llm.calls[0]


@pytest.mark.asyncio()
async def test_contextualizer_wire_has_roles_and_no_text_block() -> None:
    messages = await _assembled_messages()
    assert messages[0].role == "system"
    assert messages[-1].role == "user"

    payload = json.loads(messages[-1].content)
    assert "dialog_history" not in payload
    assert payload["memory_hints"] == [_HINT]

    # I4: служебный протокол не приходит репликой диалога (в промпте пути он описан как
    # закрытый протокол — это инструкция, а не речь пользователя).
    dialog_body = "\n".join(message.content for message in messages[1:])
    assert "<<" not in dialog_body
    # I4: подсказка памяти идёт своим каналом (memory_hints), а не строкой «user: …».
    assert _HINT in payload["memory_hints"]
    assert all(_HINT not in message.content for message in messages[:-1])


@pytest.mark.asyncio()
async def test_contextualizer_history_keeps_whole_turns_and_corrections() -> None:
    messages = await _assembled_messages()
    body = "\n".join(message.content for message in messages)

    # I5: длинная реплика пользователя доходит целиком, без «…» на конце.
    history = [message for message in messages[1:-1]]
    long_turn = next(message for message in history if message.content.startswith("Вот обращение"))
    assert long_turn.content == _LONG_ASK
    assert not any(message.content.endswith("…") for message in history)

    # Коррекция: отменённый клиент не доходит, актуальный — доходит. Политика применена
    # один раз — на мосту (`_dialog_window_json`), поэтому guard-реплика не дублируется.
    assert "ORION-7" not in body
    assert "VEGA-9" in body
