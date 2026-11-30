"""D1: `rewritten_query` — запрос пользователя, а не ответ ассистента (055).

Улики из лога 21.11: пользователь пишет «ты вообще понимаешь о чем мы с тобой
разговариваем?», а Contextualizer возвращает `rewritten_query` = «Геннадий, прошу
прощения за путаницу. Я действительно потерял нить разговора…» — то есть переписал
реплику пользователя в ответ ассистента. Дальше этот текст идёт и в воркер, и в
трассу, поэтому извинение из контракта — не стилистика, а подмена автора реплики.
"""

from __future__ import annotations

import json

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from palatium_ai.application.agents.context_enricher import CONTEXTUALIZER_CONFIG, ContextualizerAgent
from palatium_ai.application.agents.context_enricher.continuation.parsing import parse_contextualizer_output
from palatium_ai.application.agents.context_enricher.continuation.prompts import CONTEXTUALIZER_SYSTEM_PROMPT
from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.orchestration.agent_bridge import (
    contextualizer_output_to_task_result,
    contextualizer_to_agent_input,
)
from palatium_ai.domain.memory.contextualizer import ContextualizerInput
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from palatium_ai.domain.policies.rewrite_voice import RewriteVoicePolicy
from tests.conftest import FakeLLMPort

_PRIOR = "Индексы PostgreSQL ускоряют выборку по колонке."
_PUSHBACK = "ты вообще понимаешь о чем мы с тобой разговариваем?"

#: Дословные `rewritten_query` из трасс 21.11 (`524c577b`, `5c58e8de`, `2e63ffef`).
_ASSISTANT_REPLY_REWRITES = (
    "Геннадий, извини за технический сбой. Я запомнил, что тебя зовут Геннадий. Чем могу помочь?",
    "Геннадий, извините за путаницу. Я ошибочно предположил…",
    "Геннадий, прошу прощения за путаницу. Я действительно потерял нить разговора…",
)


def _window() -> DialogTurnWindow:
    return DialogTurnWindow(
        thread_id="th-d1",
        turns=(
            DialogTurn(
                id=uuid4(),
                thread_id="th-d1",
                role="user",
                content="покажи примеры индексов",
                seq=0,
                created_at=datetime.now(UTC),
            ),
            DialogTurn(
                id=uuid4(),
                thread_id="th-d1",
                role="assistant",
                content=_PRIOR,
                seq=1,
                created_at=datetime.now(UTC),
            ),
        ),
    )


def _raw(rewritten: str, *, kind: str = "answer") -> str:
    return json.dumps(
        {
            "rewritten_query": rewritten,
            "continuation_kind": kind,
            "confidence": 0.9,
            "refers_to_prior": True,
            "prior_assistant_excerpt": _PRIOR,
            "reasoning": "pushback on the prior answer",
        },
        ensure_ascii=False,
    )


async def _contextualize(llm: FakeLLMPort, user_text: str) -> object:
    harness = Harness(llm=llm)
    agent = ContextualizerAgent(harness, CONTEXTUALIZER_CONFIG)
    task_input = ContextualizerInput(
        task_id="t-d1",
        user_text=user_text,
        dialog_window=_window(),
        task_kind="knowledge_request",
    )
    output = await harness.execute_with_guardrails(
        agent,
        contextualizer_to_agent_input(
            task_input,
            trace_id="trace-d1",
            thread_id=task_input.dialog_window.thread_id,
        ),
    )
    return contextualizer_output_to_task_result(
        output,
        task_id=task_input.task_id,
        agent_role=agent.config.role,
    )


@pytest.mark.parametrize("rewritten", _ASSISTANT_REPLY_REWRITES)
def test_an_assistant_reply_cannot_be_the_rewritten_query(rewritten: str) -> None:
    with pytest.raises(ValueError, match="assistant"):
        parse_contextualizer_output(_raw(rewritten), dialog_window=_window())


def test_the_reason_is_one_of_the_closed_voice_violations() -> None:
    reasons = {RewriteVoicePolicy.detect(rewritten) for rewritten in _ASSISTANT_REPLY_REWRITES}
    assert None not in reasons
    assert reasons <= {"apology", "self_diagnosis", "service_offer", "self_memory_claim"}


def test_a_user_ask_in_the_user_voice_parses() -> None:
    out = parse_contextualizer_output(
        _raw("объясни, почему предыдущий ответ был про индексы PostgreSQL, а вопрос был про госпошлину"),
        dialog_window=_window(),
    )
    assert out.continuation_kind == "answer"
    assert "госпошлину" in out.rewritten_query


def test_a_request_to_apologise_is_the_user_ask_not_an_apology() -> None:
    """«извинись» — просьба пользователя; «извини/прошу прощения» — речь ассистента."""
    out = parse_contextualizer_output(
        _raw("объясни, как извиниться перед коллегой за задержку ответа"),
        dialog_window=_window(),
    )
    assert out.rewritten_query.startswith("объясни")


def test_a_what_should_i_do_question_is_the_user_ask() -> None:
    """«что нужно сделать, чтобы …» — законный запрос; гейт ловит только «что могу сделать»."""
    out = parse_contextualizer_output(
        _raw("объясни, что нужно сделать, чтобы оспорить штраф в суде"),
        dialog_window=_window(),
    )
    assert out.rewritten_query.startswith("объясни")


@pytest.mark.asyncio()
async def test_the_turn_falls_back_to_the_users_own_words() -> None:
    """Отказ контракта — не тихий пропуск: ход partial, rewrite = слова пользователя."""
    llm = FakeLLMPort(_raw(_ASSISTANT_REPLY_REWRITES[2]))
    result = await _contextualize(llm, _PUSHBACK)
    assert result.output is not None
    assert result.output.rewritten_query == _PUSHBACK
    assert result.status == "partial"
    assert result.error is not None
    assert "assistant" in result.error


def test_the_prompt_states_the_voice_contract() -> None:
    prompt = " ".join(CONTEXTUALIZER_SYSTEM_PROMPT.casefold().split())
    assert "never the assistant's reply" in prompt
    assert "rewritten_query" in prompt


def test_the_prompt_does_not_ask_the_model_to_apologise() -> None:
    """Мутация D1: вернуть в промпт «извинись»/«как ассистент должен ответить» ⇒ RED."""
    prompt = " ".join(CONTEXTUALIZER_SYSTEM_PROMPT.casefold().split())
    for directive in (
        "извинись",
        "извинитесь",
        "признай ошибку",
        "признай свою ошибку",
        "попроси прощения",
        "как ассистент должен ответить",
        "how the assistant should respond",
        "apologise in the rewritten",
        "apologize in the rewritten",
    ):
        assert directive not in prompt
