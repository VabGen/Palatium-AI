"""D2 golden: ход отвечает на все требования пользователя, а не на их часть.

Улика 21.11 (`nodes.py:430`): `raw_chars=14 → rewritten_chars=428` (30×), 43→299,
47→269, 61→156, 55→183; warning `contextualizer.rewrite_dropped_user_ask` шёл, но на ход
не влиял. Ниже два факта, видимых вниз по потоку:

1. «покажи отчёт и дай рекомендации» → rewrite только про отчёт: эффективный запрос хода
   остаётся полным (слова пользователя), Contextualizer помечен `partial` — потеря
   требования видна, а не проглочена.
2. self-contained (`new_topic`) ход с rewrite в 2× длиннее запроса: раздутая масса не
   становится запросом хода — она требования, которых пользователь не высказывал.
"""

from __future__ import annotations

import json

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from palatium_ai.application.agents.context_enricher import CONTEXTUALIZER_CONFIG, ContextualizerAgent
from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.orchestration import nodes
from palatium_ai.application.orchestration.nodes import continuation_node
from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.memory.budget import MemoryPromptBudget
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from tests.conftest import FakeLLMPort

_PRIOR = "Индексы PostgreSQL начинаются с B-tree и ускоряют выборку по колонке."
_STACKED_ASK = "покажи отчёт и дай рекомендации"
_PARTIAL_REWRITE = "Покажи отчёт по индексам PostgreSQL за квартал."
_SELF_CONTAINED_ASK = "сравни условия аренды офиса в Минске и Бресте для компании"
_INVENTED_CONSTRAINTS = (
    "Сравни условия аренды офиса в Минске и Бресте для компании за 2026 год, с учётом ставок, коммунальных платежей и индексации."
)


class _SpyLogger:
    """Записывает события и поля; текст реплик в полях — предмет проверки."""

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
        thread_id="th-d2-golden",
        turns=(
            DialogTurn(
                id=uuid4(),
                thread_id="th-d2-golden",
                role="user",
                content="покажи примеры индексов",
                seq=0,
                created_at=datetime.now(UTC),
            ),
            DialogTurn(
                id=uuid4(),
                thread_id="th-d2-golden",
                role="assistant",
                content=_PRIOR,
                seq=1,
                created_at=datetime.now(UTC),
            ),
        ),
    )


def _completion(
    *,
    rewritten: str,
    kind: str,
    refers_to_prior: bool,
    excerpt: str | None,
) -> str:
    return json.dumps(
        {
            "rewritten_query": rewritten,
            "continuation_kind": kind,
            "confidence": 0.9,
            "refers_to_prior": refers_to_prior,
            "prior_assistant_excerpt": excerpt,
            "reasoning": "D2 fixture",
        },
        ensure_ascii=False,
    )


def _state(user_text: str) -> AgentGraphState:
    classification = IntentTaskResult(
        task_id="task-d2-golden",
        agent_role="intent_classifier",
        status="success",
        confidence=0.9,
        output=IntentClassifierOutput(
            task_kind="knowledge_request",
            requires_mcp=False,
            grounding="none",
            confidence=0.9,
            reasoning="D2 fixture",
        ),
    )
    return AgentGraphState(
        task_id="task-d2-golden",
        thread_id="th-d2-golden",
        user_text=user_text,
        dialog_window=_window(),
        classification=classification,
        prompt_budget=MemoryPromptBudget(),
        use_memory=False,
    )


async def _run(state: AgentGraphState, completion: str) -> dict[str, Any]:
    harness = Harness(llm=FakeLLMPort(completion))
    agent = ContextualizerAgent(harness, CONTEXTUALIZER_CONFIG)
    return await continuation_node(state, agent, harness)


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_dropped_requirement_is_rebuilt_from_the_user_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spy = _SpyLogger()
    monkeypatch.setattr(nodes, "logger", spy)
    before = agent_metrics.error_count("context_enricher", "continuation_rewrite_dropped_ask")

    update = await _run(
        _state(_STACKED_ASK),
        _completion(
            rewritten=_PARTIAL_REWRITE,
            kind="answer",
            refers_to_prior=True,
            excerpt=_PRIOR,
        ),
    )

    assert update["effective_user_text"] == _STACKED_ASK, "ход отвечает на все требования"
    assert "рекомендации" in update["effective_user_text"]

    contextualization = update["contextualization"]
    assert contextualization is not None
    assert contextualization.status == "partial", "потеря требования видна, а не молчит"
    assert contextualization.error is not None
    assert "requirement" in contextualization.error

    applied = [fields for event, fields in spy.events if event == "contextualizer.rewrite_applied"]
    assert applied, "дифф пишется на каждый rewrite"
    fields = applied[-1]
    assert fields["requirement_dropped"] is True
    assert fields["requirements_lost"] == 1
    assert fields["effective"] == "raw"
    for key, value in fields.items():
        assert isinstance(value, (int, bool, str)), key
    assert _PARTIAL_REWRITE not in json.dumps(fields, ensure_ascii=False, default=str)

    warnings = [fields for event, fields in spy.events if event == "WARNING:contextualizer.rewrite_dropped_user_ask"]
    assert warnings, "тот же warning, что и раньше, теперь с диффом"
    assert warnings[-1]["requirement_dropped"] is True
    assert warnings[-1]["added_chars"] == len(_PARTIAL_REWRITE) - len(_STACKED_ASK)

    assert agent_metrics.error_count("context_enricher", "continuation_rewrite_dropped_ask") == before + 1


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_ballooned_self_contained_rewrite_does_not_become_the_turn_ask(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spy = _SpyLogger()
    monkeypatch.setattr(nodes, "logger", spy)
    before = agent_metrics.error_count("context_enricher", "continuation_rewrite_ballooned")

    update = await _run(
        _state(_SELF_CONTAINED_ASK),
        _completion(
            rewritten=_INVENTED_CONSTRAINTS,
            kind="new_topic",
            refers_to_prior=False,
            excerpt=None,
        ),
    )

    assert update["effective_user_text"] == _SELF_CONTAINED_ASK, "раздутая масса — не запрос хода"
    contextualization = update["contextualization"]
    assert contextualization is not None
    assert contextualization.status == "success", "требования сохранены: partial здесь не нужен"

    applied = [fields for event, fields in spy.events if event == "contextualizer.rewrite_applied"]
    assert applied
    fields = applied[-1]
    assert fields["ballooned"] is True
    assert fields["requirement_dropped"] is False
    assert fields["effective"] == "raw"
    assert agent_metrics.error_count("context_enricher", "continuation_rewrite_ballooned") == before + 1


# ---------------------------------------------------------------------------
# Шаг 2 / G2: гейт самодостаточности — «слова пользователя дословно».
# ---------------------------------------------------------------------------

_PARAPHRASE_REWRITE = "Сравнить арендные условия офисов в Минске и Бресте для компании."


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_self_contained_paraphrase_does_not_become_the_turn_ask(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Самодостаточный ход: пересказ без раздувания всё равно не запрос хода.

    До шага 2 пересказ проходил: раздувания нет, требования сохранены — значит rewrite
    считался допустимым, хотя человек ничего не эллиптировал и переписывать было нечего.
    """
    spy = _SpyLogger()
    monkeypatch.setattr(nodes, "logger", spy)

    update = await _run(
        _state(_SELF_CONTAINED_ASK),
        _completion(
            rewritten=_PARAPHRASE_REWRITE,
            kind="new_topic",
            refers_to_prior=False,
            excerpt=None,
        ),
    )

    assert update["effective_user_text"] == _SELF_CONTAINED_ASK, "самодостаточный ход — слова пользователя"

    decisions = [fields for event, fields in spy.events if event == "contextualizer.rewrite_acceptance"]
    assert decisions, "решение гейта пишется на каждый ход"
    fields = decisions[-1]
    assert fields["accepted"] is False
    assert fields["reason"] == "self_contained:new_topic"
    assert fields["continuation_kind"] == "new_topic"
    # I4/020: только числа, флаги и имя оси — ни реплики, ни пересказа.
    for key, value in fields.items():
        assert isinstance(value, (int, bool, str)), key
    assert _PARAPHRASE_REWRITE not in json.dumps(fields, ensure_ascii=False, default=str)


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_ballooned_continuation_stays_telemetry_not_a_rejection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Продолжение: раздувание остаётся телеметрией (решение владельца 2026-12-08).

    Расширение эллиптической реплики — работа Contextualizer (канон 055), поэтому гейт
    самодостаточности её не отменяет: rewrite уходит в ход, баллон только в лог.
    """
    spy = _SpyLogger()
    monkeypatch.setattr(nodes, "logger", spy)
    ask = "покажи примеры индексов postgresql и объясни когда они ускоряют выборку"
    # Balloon, not an invented object: «в отчёте» would name a document the ask and the
    # last turns never mention, and seam 3a (owner step 4) rejects exactly that. The
    # continuation decision here is about expansion, so the fixture stays on the topic.
    rewrite = (
        "Покажи примеры индексов PostgreSQL и объясни, когда они ускоряют выборку по колонке, "
        "с учётом селективности, плана запроса и объёма таблицы при сортировке."
    )

    update = await _run(
        _state(ask),
        _completion(rewritten=rewrite, kind="answer", refers_to_prior=True, excerpt=_PRIOR),
    )

    assert update["effective_user_text"] == rewrite
    decisions = [fields for event, fields in spy.events if event == "contextualizer.rewrite_acceptance"]
    assert decisions
    assert decisions[-1]["accepted"] is True
    assert decisions[-1]["reason"] == "prior_dependent:answer"
    assert decisions[-1]["ballooned"] is True


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_continuation_rewrite_may_not_invent_a_document_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Seam 3a (owner step 4): expanding an elliptical reply is licensed, inventing is not.

    The turn is a continuation (so the self-containment gate must not reject the
    expansion), but «в отчёте» names a document object that appears neither in the ask
    nor in the recent turns — the rewrite does not become the turn's ask.
    """
    spy = _SpyLogger()
    monkeypatch.setattr(nodes, "logger", spy)
    ask = "покажи примеры индексов postgresql и объясни когда они ускоряют выборку"
    rewrite = (
        "Покажи примеры индексов PostgreSQL и объясни, когда они ускоряют выборку по колонке "
        "в отчёте, с учётом селективности, плана запроса и объёма таблицы."
    )

    update = await _run(
        _state(ask),
        _completion(rewritten=rewrite, kind="answer", refers_to_prior=True, excerpt=_PRIOR),
    )

    assert update["effective_user_text"] == ask
    decisions = [fields for event, fields in spy.events if event == "contextualizer.rewrite_acceptance"]
    assert decisions
    assert decisions[-1]["accepted"] is False
    assert decisions[-1]["reason"] == "invented_document_object"
