# tests/unit/test_intent_classifier.py

"""Тесты IntentClassifierAgent (BaseAgent + Harness)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest

from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.agents.intent_classifier import INTENT_CLASSIFIER_CONFIG, IntentClassifierAgent
from palatium_ai.application.agents.intent_classifier.config import (
    INTENT_CLASSIFIER_INCOMPLETE_REPAIR_TOKENS,
    INTENT_CLASSIFIER_MAX_OUTPUT_TOKENS,
)
from palatium_ai.application.agents.intent_classifier.prompts import INTENT_CLASSIFIER_SYSTEM_PROMPT
from palatium_ai.application.orchestration.agent_bridge import intent_output_to_task_result, intent_to_agent_input
from palatium_ai.domain.agents.intent import IntentClassifierInput
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion, LLMResponseFormat, LLMStreamDelta
from palatium_ai.domain.policies.types import VERBATIM_EXTRACTION_CAPABILITY
from tests.conftest import FakeLLMPort


class _IncompleteThenOkLLM:
    """First reply truncates (``length``); second is a complete classifier JSON."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self._index = 0
        self._ok = (
            '{"task_kind":"social_conversation","requires_mcp":false,'
            '"requires_user_choice":false,"underspecification_kind":"none",'
            '"candidate_capabilities":[],"grounding":"none","grounding_reason":"greeting",'
            '"transformation":"none","file_reference":"none","identity_ask_axis":"none",'
            '"attachment_scope":"auto","attachment_kind":"any","attachment_focus":"none",'
            '"response_shape":"auto","memory_mutation":"none","memory_text":"",'
            '"memory_key":"","residual_ask":false,"confidence":0.9,"reasoning":"hi"}'
        )

    async def generate(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: object = None,
        response_schema: object = None,
        timeout_seconds: float | None = None,
        reasoning_effort: str | None = None,
        verbosity: str | None = None,
    ) -> LLMCompletion:
        _ = messages, temperature, response_format, response_model, response_schema
        _ = timeout_seconds, reasoning_effort, verbosity
        self.calls.append({"max_tokens": max_tokens})
        if self._index == 0:
            self._index += 1
            return LLMCompletion(
                content='{"task_kind":"social_conversation","reasoning":"' + ("x" * 2000),
                model=model or "test-model",
                finish_reason="length",
            )
        self._index += 1
        return LLMCompletion(content=self._ok, model=model or "test-model", finish_reason="stop")

    async def generate_stream(
        self,
        messages: list[ChatMessage],
        **kwargs: Any,
    ) -> AsyncIterator[LLMStreamDelta]:
        completion = await self.generate(messages, **kwargs)
        yield LLMStreamDelta(content=completion.content, finish_reason=completion.finish_reason)


async def _classify(llm: FakeLLMPort, task_input: IntentClassifierInput):
    harness = Harness(llm=llm)
    agent = IntentClassifierAgent(harness, INTENT_CLASSIFIER_CONFIG)
    agent_input = intent_to_agent_input(
        task_input,
        trace_id="trace-1",
        thread_id="thread-1",
    )
    output = await harness.execute_with_guardrails(agent, agent_input)
    return intent_output_to_task_result(
        output,
        task_id=task_input.task_id,
        agent_role=agent.config.role,
    )


@pytest.mark.asyncio()
async def test_intent_classifier_success() -> None:
    llm = FakeLLMPort(
        '{"task_kind": "knowledge_request", "requires_mcp": true, "candidate_capabilities": ["search","retrieve"], "confidence": 0.92, "reasoning": "User asks to find data"}',
    )
    result = await _classify(
        llm,
        IntentClassifierInput(task_id="t1", text="Find the Q3 report"),
    )

    assert result.status == "success"
    assert result.output is not None
    assert result.output.task_kind == "knowledge_request"
    assert result.output.requires_mcp is True
    assert result.confidence == pytest.approx(0.92)


@pytest.mark.asyncio()
async def test_intent_classifier_low_confidence_partial() -> None:
    llm = FakeLLMPort(
        '{"task_kind": "clarification_needed", "requires_mcp": false, "candidate_capabilities": [], "confidence": 0.4, "reasoning": "Ambiguous request"}',
    )
    result = await _classify(
        llm,
        IntentClassifierInput(task_id="t2", text="maybe something"),
    )

    assert result.status == "partial"
    assert result.output is not None
    assert result.output.task_kind == "clarification_needed"


@pytest.mark.asyncio()
async def test_intent_classifier_invalid_json_failure() -> None:
    llm = FakeLLMPort("not json at all")
    result = await _classify(
        llm,
        IntentClassifierInput(task_id="t3", text="hello"),
    )

    assert result.status == "failure"
    assert result.output is None
    assert result.error is not None


@pytest.mark.asyncio()
async def test_intent_classifier_repairs_truncated_length_once() -> None:
    """``finish_reason=length`` must not fall through to invalid_json without a repair."""
    llm = _IncompleteThenOkLLM()
    result = await _classify(llm, IntentClassifierInput(task_id="t3b", text="привет"))

    assert result.status == "success"
    assert result.output is not None
    assert result.output.task_kind == "social_conversation"
    assert len(llm.calls) == 2
    assert llm.calls[0]["max_tokens"] == INTENT_CLASSIFIER_MAX_OUTPUT_TOKENS
    assert llm.calls[1]["max_tokens"] == INTENT_CLASSIFIER_INCOMPLETE_REPAIR_TOKENS


@pytest.mark.asyncio()
async def test_intent_classifier_user_choice_cap_owned_by_policy() -> None:
    llm = FakeLLMPort(
        '{"task_kind":"knowledge_request","requires_mcp":false,"requires_user_choice":false,'
        '"underspecification_kind":"none","candidate_capabilities":["user_choice"],'
        '"confidence":0.91,"reasoning":"menu ask"}',
    )
    result = await _classify(
        llm,
        IntentClassifierInput(task_id="t4", text="pick a topic"),
    )

    assert result.output is not None
    assert result.output.requires_user_choice is True
    assert result.output.task_kind == "clarification_needed"
    assert result.output.underspecification_kind == "discrete_choice"


def test_intent_prompt_tags_verbatim_extraction() -> None:
    assert VERBATIM_EXTRACTION_CAPABILITY in INTENT_CLASSIFIER_SYSTEM_PROMPT
    for phrase in ("дай текст", "OCR", "дословно"):
        assert phrase in INTENT_CLASSIFIER_SYSTEM_PROMPT


@pytest.mark.asyncio()
async def test_intent_classifier_keeps_verbatim_extraction() -> None:
    user_text = "дай текст файла дословно"
    llm = FakeLLMPort(
        '{"task_kind":"knowledge_request","requires_mcp":false,"requires_user_choice":false,'
        '"underspecification_kind":"none","candidate_capabilities":["verbatim_extraction"],'
        '"confidence":0.9,"reasoning":"exact text"}',
    )
    result = await _classify(llm, IntentClassifierInput(task_id="t5", text=user_text))

    assert result.output is not None
    assert VERBATIM_EXTRACTION_CAPABILITY in result.output.candidate_capabilities
    sent = "\n".join(message.content for message in llm.calls[0])
    assert user_text in sent
    assert VERBATIM_EXTRACTION_CAPABILITY in sent
