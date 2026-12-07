"""I13 — the turn budget holds, and exhaustion ends in a terminal writer, not in silence.

Constitution I13: «бюджет хода соблюдается; исчерпание ⇒ терминальный писатель, не тихий
обрыв и не проза без доказательств». Spec: ``docs/specs/SPEC-007.md`` §7.

The invariant is only real if it is measured on the **production trajectory**, so every test
below drives the same functions the graph drives and goes red when its guard is removed:

| Seam | Production point | Mutation that must turn this module red |
|---|---|---|
| pre-send stop (generate) | ``Harness._llm_generate_once`` | delete the ``pre_send_gate()`` call |
| pre-send stop (stream) | ``Harness._stream_once`` | delete the ``pre_send_gate()`` call |
| interception | ``node_runtime.run_logged_node`` | remove ``except BudgetExhaustedError`` |
| decision | ``nodes.route_after_worker`` | remove the early ``return`` |
| terminal writer | ``nodes.formatter_node`` | remove the early terminal branch |

A model of the verdict (``headroom``) proves none of them: that arithmetic is already pinned
by ``tests/contract/test_turn_budget_guard.py``.
"""

from __future__ import annotations

from time import monotonic
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.orchestration import nodes
from palatium_ai.application.orchestration.node_runtime import node_circuit, reset_node_circuits_for_tests, run_logged_node
from palatium_ai.application.services.turn_budget_guard import turn_budget_slot
from palatium_ai.core.observability.turn_tokens import turn_token_usage
from palatium_ai.domain.agents.agent_config import AgentConfig
from palatium_ai.domain.agents.base import BaseAgent
from palatium_ai.domain.agents.messages import AgentInput, AgentOutput
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion, LLMUsage
from palatium_ai.domain.policies.continuity import EffectiveRoutingIntent
from palatium_ai.domain.policies.turn_budget import BudgetExhaustedError, TurnBudget

_CONFIG = AgentConfig(
    name="researcher",
    role="researcher",
    model_tier="mid",
    allowed_tools=(),
    confidence_threshold=0.0,
)

_STOPPED = BudgetExhaustedError(axis="calls", limit=6.0, actual=6.0)


def _budget(*, calls: int) -> TurnBudget:
    return TurnBudget(
        max_llm_calls=calls,
        latency_budget_ms=25_000,
        max_cost_usd=0.5,
        started_at_monotonic=monotonic(),
    )


def _no_chunks() -> Any:
    """An async iterator that yields nothing (the stream path is refused before iterating)."""

    async def _iterate() -> Any:
        return
        yield ""  # pragma: no cover — unreachable by construction of an empty stream

    return _iterate()


class _RecordingLLM:
    """Counts provider calls; both paths must stay at zero when the budget is gone."""

    def __init__(self) -> None:
        self.generate_calls = 0
        self.stream_calls = 0

    async def generate(self, messages: list[ChatMessage], **controls: object) -> LLMCompletion:
        _ = messages, controls
        self.generate_calls += 1
        return LLMCompletion(
            content="{}",
            model="tier-mid",
            usage=LLMUsage(prompt_tokens=5, completion_tokens=1, total_tokens=6),
        )

    async def generate_stream(self, messages: list[ChatMessage], **controls: object) -> Any:
        _ = messages, controls
        self.stream_calls += 1
        return _no_chunks()


def _intent(task_kind: str = "knowledge_request") -> EffectiveRoutingIntent:
    return EffectiveRoutingIntent(
        task_kind=task_kind,  # type: ignore[arg-type]
        requires_mcp=False,
        grounding="none",
        grounding_reason="test",
        reasoning="test",
    )


def _state(**extra: Any) -> dict[str, Any]:
    state: dict[str, Any] = {
        "task_id": "task-1",
        "thread_id": "thread-1",
        "user_text": "разбери мой файл",
        "response_locale": "ru-RU",
        "routing_intent": _intent(),
    }
    state.update(extra)
    return state


@pytest.mark.asyncio()
async def test_the_generate_path_refuses_before_the_provider_is_touched() -> None:
    llm = _RecordingLLM()
    harness = Harness(llm=llm)  # type: ignore[arg-type]

    with turn_token_usage() as tokens, turn_budget_slot(started_at_monotonic=monotonic()) as slot:
        slot.bind(_budget(calls=0), enforcement="enforce")

        with pytest.raises(BudgetExhaustedError):
            await harness.call_llm(_CONFIG, [ChatMessage(role="user", content="разбери файл")])

    assert llm.generate_calls == 0, "I13: a request the turn cannot afford must not leave"
    assert tokens.attempts == 0, "I13: a refused request is not spend"


@pytest.mark.asyncio()
async def test_the_stream_path_refuses_before_the_first_token() -> None:
    """The refusal happens before any chunk, so no UI can be left half-painted."""
    llm = _RecordingLLM()
    harness = Harness(llm=llm)  # type: ignore[arg-type]

    with turn_token_usage(), turn_budget_slot(started_at_monotonic=monotonic()) as slot:
        slot.bind(_budget(calls=0), enforcement="enforce")

        with pytest.raises(BudgetExhaustedError):
            await harness.call_llm_stream(_CONFIG, [ChatMessage(role="user", content="разбери файл")])

    assert llm.stream_calls == 0


@pytest.mark.asyncio()
async def test_the_node_runtime_turns_the_stop_into_state_not_into_a_crash() -> None:
    reset_node_circuits_for_tests()
    agent = SimpleNamespace(config=_CONFIG)

    async def _refused() -> tuple[Any, object]:
        raise _STOPPED

    update = await run_logged_node(
        agent=agent,
        node_name="researcher",
        state=_state(),
        run=_refused,
    )

    assert update["budget_exhausted"] == "calls"
    # A budget stop is not a node defect: the circuit must stay closed, or every later turn
    # would inherit an open breaker from a decision the code made on purpose.
    assert node_circuit("researcher").consecutive_failures == 0


def test_the_router_never_continues_a_spent_turn() -> None:
    state = _state(budget_exhausted="calls", refusal_reason="", requires_clarification=False)

    assert nodes.route_after_worker(state) == nodes.GRAPH_NODE_FORMATTER
    assert nodes.route_after_critic(state) == nodes.GRAPH_NODE_FORMATTER
    assert nodes.route_after_intent(state) == nodes.GRAPH_NODE_FORMATTER


@pytest.mark.asyncio()
async def test_the_formatter_renders_the_terminal_answer_without_a_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If the early branch is removed, the node would reach for a model that has no budget."""
    agent = SimpleNamespace(config=_CONFIG)

    class _ForbiddenHarness:
        async def execute_with_guardrails(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("I13: the terminal writer must not call a model")

    state = _state(budget_exhausted="calls")
    update = await nodes.formatter_node(state, agent, _ForbiddenHarness())  # type: ignore[arg-type]

    formatted = update.get("formatted")
    assert formatted is not None, "I13: exhaustion must end in a terminal answer, not in silence"
    assert formatted.status == "partial"
    assert formatted.error == "budget_exhausted:calls"


@pytest.mark.asyncio()
async def test_a_greeting_turn_answers_even_when_its_only_call_is_gone() -> None:
    """Exhausted social owes an honest exit: no canned greeting, still a terminal answer (I13).

    ADR 0020 / 0028: the live greeting is composed by the writer. When that one call is
    gone, the turn names the spent budget instead of shipping a template that pretends
    the model answered.
    """
    from palatium_ai.application.orchestration import writer

    state = _state(
        routing_intent=_intent("social_conversation"),
        budget_exhausted="calls",
        user_text="привет",
    )
    rendered = writer.render_budget_exhausted(state)

    assert rendered is not None
    assert rendered.status == "partial"
    text = rendered.output.plain_text().strip()
    assert text, "I13: the user still gets an answer"
    assert "лимит" in text.lower()


class _RaisingAgent(BaseAgent):
    """An agent whose ``run`` raises the exception under test at the boundary."""

    def __init__(self, harness: Harness, config: AgentConfig, exc: Exception) -> None:
        super().__init__(harness, config)
        self._exc = exc

    def get_required_context_keys(self) -> list[str]:
        return []

    def get_available_tools(self) -> list[str]:
        return []

    async def run(self, input: AgentInput) -> AgentOutput:
        raise self._exc


def _agent_input() -> AgentInput:
    return AgentInput(task_id=uuid4(), trace_id="trace-i13", instruction="проверка границы")


@pytest.mark.asyncio()
async def test_any_other_exception_becomes_a_failure_output() -> None:
    """030 п.8 carve-out: only ``BudgetExhaustedError`` escapes an agent.

    The carve-out is narrow on purpose. If it were not, the next developer would read a
    ``raise`` in an agent as permission to let any exception out, and a tool crash would
    become an unhandled turn instead of an ``AgentOutput(status="failure")`` the graph can
    route. This test is the other half of the rule added to 030 п.8.
    """
    harness = Harness(llm=_RecordingLLM())  # type: ignore[arg-type]
    output = await harness.execute_with_guardrails(
        _RaisingAgent(harness, _CONFIG, RuntimeError("tool exploded")),
        _agent_input(),
    )

    assert output.status == "failure", "a non-budget exception must not escape the boundary"
    assert output.error_message is not None
    assert "tool exploded" in output.error_message


@pytest.mark.asyncio()
async def test_a_budget_stop_is_the_one_exception_that_crosses_the_boundary() -> None:
    harness = Harness(llm=_RecordingLLM())  # type: ignore[arg-type]

    with pytest.raises(BudgetExhaustedError):
        await harness.execute_with_guardrails(
            _RaisingAgent(harness, _CONFIG, _STOPPED),
            _agent_input(),
        )


@pytest.mark.asyncio()
async def test_a_turn_stopped_before_classification_ends_with_an_honest_exit() -> None:
    """Defect ②: the budget may end before the ask is classified — never assume a greeting.

    The provider must stay untouched (the gate stands in front of the classifier's LLM),
    the turn must not gain a guessed ``classification`` / ``routing_intent``, and the
    Formatter must answer with the missing-classification copy. ``ContinuityPolicy`` would
    otherwise fall back to ``clarification_needed`` and render a card the user never asked
    for — which is exactly how «привет» used to come back as a clarification.
    """
    from palatium_ai.application.agents.intent_classifier import INTENT_CLASSIFIER_CONFIG, IntentClassifierAgent

    llm = _RecordingLLM()
    harness = Harness(llm=llm)  # type: ignore[arg-type]
    agent = IntentClassifierAgent(harness, INTENT_CLASSIFIER_CONFIG)
    state: dict[str, Any] = {
        "task_id": "task-1",
        "thread_id": "thread-1",
        "user_text": "привет",
        "response_locale": "ru-RU",
    }

    with turn_token_usage(), turn_budget_slot(started_at_monotonic=monotonic()) as slot:
        slot.bind(_budget(calls=0), enforcement="enforce", task_kind="social_conversation")
        update = await nodes.intent_classifier_node(state, agent, harness)

    assert llm.generate_calls == 0, "I13: pre-route/gate refuses before any provider call"
    assert update.get("budget_exhausted") == "calls"
    assert "classification" not in update, "an unclassified turn must not invent a label"

    class _ForbiddenHarness:
        async def execute_with_guardrails(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("I13: the terminal writer must not call a model")

    formatted_update = await nodes.formatter_node(
        {**state, **update},  # type: ignore[typeddict-item]
        SimpleNamespace(config=_CONFIG),  # type: ignore[arg-type]
        _ForbiddenHarness(),  # type: ignore[arg-type]
    )
    formatted = formatted_update.get("formatted")
    assert formatted is not None, "I13: the turn must end with a terminal answer"
    assert formatted.status == "partial"
    text = formatted.output.plain_text().lower() if formatted.output is not None else ""
    assert "определить" in text, "the honest exit names the missing classification"
    assert "здравствуйте" not in text, "an unclassified turn must never be greeted by default"
