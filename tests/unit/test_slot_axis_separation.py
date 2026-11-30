"""C11b: ``slot_filled_by_prior`` и ``choice_slot_filled`` — две разные оси, не синонимы.

Аудит 20.11 (§24): лог-поле ``slot_filled_by_prior`` писалось из
``ContextualizerOutput.choice_slot_filled`` — производной оси «слот закрыт резюмом HITL».
Имя обещало сырой ответ модели, поэтому сверять его с дрейфом контекстуализатора (C1) было
нельзя: поле выглядело как признание модели, а было нашим выводом.

Ключевое, что защищается тестами:

* сырая ось модели сохраняется в ``ContextualizerOutput`` как есть;
* производная ось (только prior-bound answer) остаётся отдельной и не подменяет сырую;
* событие ``agent.turn.reasoning`` несёт обе оси под своими именами, поэтому «почему
  ответ не переспросил» разбирается без догадок.
"""

from __future__ import annotations

import json

from typing import cast

from palatium_ai.application.agents.context_enricher.continuation.parsing import (
    parse_contextualizer_output,
)
from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.application.services.turn_reasoning_audit import turn_reasoning_fields
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.content.content_document import ContentDocument, ParagraphBlock
from palatium_ai.domain.memory.contextualizer import ContextualizerOutput, ContextualizerTaskResult


def _payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "rewritten_query": "перечитай файл и перескажи",
        "continuation_kind": "answer",
        "confidence": 0.9,
        "refers_to_prior": True,
        "slot_filled_by_prior": True,
        "reasoning": "prior-bound answer",
    }
    payload.update(overrides)
    return payload


def _result() -> FormatterTaskResult:
    document = ContentDocument(
        schema_version=1,
        locale="ru-RU",
        title="",
        blocks=(ParagraphBlock(text="Короткий ответ."),),
        actions=(),
        meta={"confidence": 1, "requires_review": False, "source_refs": [], "interaction": "none"},
    )
    return FormatterTaskResult(
        task_id="task-1",
        agent_role="formatter",
        status="success",
        confidence=0.9,
        requires_review=False,
        output=document,
    )


def _state(output: ContextualizerOutput) -> AgentGraphState:
    return cast(
        "AgentGraphState",
        {
            "contextualization": ContextualizerTaskResult(
                task_id="task-1",
                agent_role="contextualizer",
                status="success",
                confidence=output.confidence,
                requires_review=False,
                output=output,
            ),
        },
    )


def _output(**overrides: object) -> ContextualizerOutput:
    base: dict[str, object] = {
        "rewritten_query": "перечитай файл и перескажи",
        "continuation_kind": "answer",
        "confidence": 0.9,
        "refers_to_prior": True,
        "reasoning": "prior-bound answer",
        "slot_filled_by_prior": True,
        "choice_slot_filled": True,
    }
    base.update(overrides)
    return ContextualizerOutput(**base)  # type: ignore[arg-type]  # значения проверяются тестами


def test_the_model_axis_is_stored_while_the_derived_axis_stays_separate() -> None:
    """``refers_to_prior=false``: модель сказала «слот заполнен», но это не choice resume."""
    parsed = parse_contextualizer_output(json.dumps(_payload(refers_to_prior=False)))

    assert parsed.slot_filled_by_prior is True
    assert parsed.choice_slot_filled is False


def test_a_resume_marks_the_choice_axis_not_the_model_axis() -> None:
    """Детерминированный HITL-resume: слот закрыт кликом, а не «модель сказала»."""
    resume = _output(slot_filled_by_prior=False, choice_slot_filled=True)

    assert resume.slot_filled_by_prior is False
    assert resume.choice_slot_filled is True


def test_the_turn_record_names_both_axes_under_their_own_names() -> None:
    fields = turn_reasoning_fields(
        _state(_output(slot_filled_by_prior=False, choice_slot_filled=True)),
        _result(),
        selected_strategy="format_only",
        response_shape="prose",
    )

    assert fields["slot_filled_by_prior"] is False
    assert fields["choice_slot_filled"] is True


def test_the_turn_record_does_not_alias_one_axis_to_the_other() -> None:
    fields = turn_reasoning_fields(
        _state(_output(slot_filled_by_prior=True, choice_slot_filled=False)),
        _result(),
        selected_strategy="format_only",
        response_shape="prose",
    )

    assert fields["slot_filled_by_prior"] is True
    assert fields["choice_slot_filled"] is False
