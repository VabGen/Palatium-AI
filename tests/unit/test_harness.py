# tests/unit/test_harness.py

"""Harness guardrails (Wave 2)."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from palatium_ai.application.agents.harness import Harness
from palatium_ai.core.exceptions import AgentExecutionError
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.observability.turn_tokens import turn_token_usage
from palatium_ai.domain.agents.agent_config import AgentConfig
from palatium_ai.domain.agents.base import BaseAgent
from palatium_ai.domain.agents.intent import IntentClassifierOutput
from palatium_ai.domain.agents.messages import AgentInput, AgentOutput
from palatium_ai.domain.llm.models import (
    ChatMessage,
    LLMCompletion,
    LLMResponseFormat,
    LLMUsage,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from palatium_ai.domain.llm.models import LLMStreamDelta


class _FakeLLMPort:
    """The two protocol members these tests never exercise.

    ``LLMPort`` is a ``Protocol``: a double with only ``generate`` is not a port, and
    mypy rejected ``Harness(llm=...)`` for exactly that. ``resolved_model`` also keeps
    the logged model honest (``harness.llm_call model=`` must never be ``None``).
    """

    @property
    def resolved_model(self) -> str:
        return "tier-small"

    def generate_stream(self, *args: object, **kwargs: object) -> AsyncIterator[LLMStreamDelta]:
        _ = args, kwargs
        raise AssertionError("this double is never streamed")


def _intent_out() -> IntentClassifierOutput:
    return IntentClassifierOutput(
        task_kind="social_conversation",
        requires_mcp=False,
        confidence=0.95,
        reasoning="stub",
    )


class _DomainAgent(BaseAgent):
    def get_required_context_keys(self) -> list[str]:
        return []

    def get_available_tools(self) -> list[str]:
        return []

    async def run(self, input: AgentInput) -> AgentOutput:
        return AgentOutput(
            task_id=input.task_id,
            status="success",
            confidence=0.95,
            output=_intent_out(),
        )


class _CapturingAgent(_DomainAgent):
    """Records the context the agent actually saw after harness sanitisation."""

    def __init__(self, harness: Harness, config: AgentConfig) -> None:
        super().__init__(harness, config)
        self.seen: AgentInput | None = None

    async def run(self, input: AgentInput) -> AgentOutput:
        self.seen = input
        return await super().run(input)


_CONFIG = AgentConfig(
    name="intent_classifier",
    role="intent_classifier",
    model_tier="mid",
    allowed_tools=(),
    confidence_threshold=0.7,
)
# One retry: a failed attempt must be visible without a multi-second backoff chain.
_RETRY_CONFIG = _CONFIG.model_copy(update={"max_retries": 2})


class _FlakyLLM(_FakeLLMPort):
    """Fails the first call, answers the retry — the shape a provider blip leaves behind."""

    def __init__(self) -> None:
        self.calls = 0

    async def generate(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: object = None,
        timeout_seconds: float | None = None,
        **_controls: object,
    ) -> LLMCompletion:
        _ = messages, temperature, max_tokens, response_format, response_model, timeout_seconds, _controls
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("upstream returned 502")
        return LLMCompletion(
            content="{}",
            model=model or "tier-mid",
            usage=LLMUsage(prompt_tokens=10, completion_tokens=2, total_tokens=12),
        )


class _EmptyThenValidLLM(_FakeLLMPort):
    """Answers ``200 OK`` with no content, then a valid payload — the observed defect."""

    def __init__(self, *, always_empty: bool = False) -> None:
        self.calls = 0
        self._always_empty = always_empty

    async def generate(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: object = None,
        timeout_seconds: float | None = None,
        **_controls: object,
    ) -> LLMCompletion:
        _ = messages, temperature, max_tokens, response_format, response_model, timeout_seconds, _controls
        self.calls += 1
        if self._always_empty or self.calls == 1:
            return LLMCompletion(content="   ", model=model or "tier-small", finish_reason="stop")
        return LLMCompletion(
            content="{}",
            model=model or "tier-small",
            usage=LLMUsage(prompt_tokens=10, completion_tokens=2, total_tokens=12),
        )


@pytest.mark.asyncio()
async def test_harness_execute_with_guardrails_success() -> None:
    harness = Harness()
    agent = _DomainAgent(harness, _CONFIG)
    output = await harness.execute_with_guardrails(
        agent,
        AgentInput(
            task_id=uuid4(),
            trace_id="trace-1",
            instruction="hello",
        ),
    )
    assert output.status == "success"
    assert output.confidence == 0.95


@pytest.mark.asyncio()
async def test_harness_execute_with_guardrails_redacts_instruction_secret() -> None:
    """A credential in the instruction is masked, not hard-failed (thread stays usable)."""
    harness = Harness()
    agent = _CapturingAgent(harness, _CONFIG)
    output = await harness.execute_with_guardrails(
        agent,
        AgentInput(
            task_id=uuid4(),
            trace_id="trace-2",
            instruction="key sk-abcdefghijklmnopqrstuvwxyz123456",
        ),
    )
    assert output.status == "success"
    assert agent.seen is not None
    assert "sk-abcdefghijklmnopqrstuvwxyz123456" not in agent.seen.instruction
    assert "[REDACTED]" in agent.seen.instruction
    assert agent_metrics.secret_redaction_count("intent_classifier", "instruction") >= 1


@pytest.mark.asyncio()
async def test_harness_execute_with_guardrails_redacts_context_secret() -> None:
    """Secrets already persisted in dialog history are masked on read, never brick the turn."""
    harness = Harness()
    agent = _CapturingAgent(harness, _CONFIG)
    poisoned = '{"role": "user", "content": "password=hunter2"}'
    output = await harness.execute_with_guardrails(
        agent,
        AgentInput(
            task_id=uuid4(),
            trace_id="trace-3",
            instruction="продолжай",
            context={"dialog_window_json": poisoned},
        ),
    )
    assert output.status == "success"
    assert agent.seen is not None
    assert "hunter2" not in agent.seen.context["dialog_window_json"]
    assert agent_metrics.secret_redaction_count("intent_classifier", "assembled_context.dialog_window_json") >= 1


@pytest.mark.asyncio()
async def test_call_llm_retries_empty_completion() -> None:
    """``200 OK`` with empty content is retried, not reported as an agent failure.

    Observed on a provider that ignored the requested structured format: the call
    succeeded, nothing was generated, and the raise only happened later in the JSON
    parser — outside the retry loop — so a provider defect became a hard failure
    (``LLMJSONError: No JSON found: ''`` in the researcher trace).
    """
    llm = _EmptyThenValidLLM()
    harness = Harness(llm=llm)
    before = agent_metrics.error_count("intent_classifier", "llm_empty_response")

    completion = await harness.call_llm(_RETRY_CONFIG, [ChatMessage(role="user", content="hi")])

    assert completion.content == "{}"
    assert llm.calls == 2
    assert agent_metrics.error_count("intent_classifier", "llm_empty_response") == before + 1


@pytest.mark.asyncio()
async def test_call_llm_empty_completion_exhausts_retries_as_agent_error() -> None:
    """Every attempt empty → typed ``AgentExecutionError``, never a silent empty answer."""
    llm = _EmptyThenValidLLM(always_empty=True)
    harness = Harness(llm=llm)

    with pytest.raises(AgentExecutionError):
        await harness.call_llm(_RETRY_CONFIG, [ChatMessage(role="user", content="hi")])

    assert llm.calls == 2


@pytest.mark.asyncio()
async def test_harness_compacts_dialog_window_json(monkeypatch: pytest.MonkeyPatch) -> None:
    """Graph dialog key is dialog_window_json — compact must not require legacy history."""
    from palatium_ai.domain.memory.compact import CompactResult
    from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow

    window = DialogTurnWindow(
        thread_id="t-compact",
        turns=(
            DialogTurn(thread_id="t-compact", role="user", content="hello " * 200, seq=0),
            DialogTurn(thread_id="t-compact", role="assistant", content="world " * 200, seq=1),
        ),
    )

    class _Builder:
        async def build(self, *args: object, **kwargs: object) -> dict[str, str]:
            _ = args, kwargs
            return {}

        async def compact(self, request: object) -> CompactResult:
            _ = request
            return CompactResult(
                dialog="COMPACTED",
                goal="g",
                plan="p",
                last_results="r",
                did_compact=True,
                method="extractive",
                tokens_before=1000,
                tokens_after=100,
                limit_tokens=500,
            )

    harness = Harness(context_builder=_Builder())  # type: ignore[arg-type]
    agent = _CapturingAgent(harness, _CONFIG)
    output = await harness.execute_with_guardrails(
        agent,
        AgentInput(
            task_id=uuid4(),
            trace_id="trace-compact",
            instruction="go",
            context={
                "dialog_window_json": window.model_dump_json(),
                "_thread_id": "t-compact",
            },
        ),
    )
    assert output.status == "success"
    assert agent.seen is not None
    assert "COMPACTED" in agent.seen.context["dialog_window_json"]
    assert agent.seen.context["goal"] == "g"


@pytest.mark.asyncio()
async def test_call_llm_records_retried_attempt() -> None:
    """A failed attempt leaves a log+metric, so a slow hop is distinguishable from a cold one.

    Without it the harness only exposes the final outcome: "14 s intent_classifier" could be
    a cold provider, a retried 5xx, or a single slow completion (040 — every call is visible).
    """
    llm = _FlakyLLM()
    harness = Harness(llm=llm)
    before = agent_metrics.error_count("intent_classifier", "llm_attempt_failed")

    completion = await harness.call_llm(_RETRY_CONFIG, [ChatMessage(role="user", content="hi")])

    assert completion.content == "{}"
    assert llm.calls == 2
    assert agent_metrics.error_count("intent_classifier", "llm_attempt_failed") == before + 1


@pytest.mark.asyncio()
async def test_a_retried_llm_call_counts_as_two_requests_for_the_turn() -> None:
    """SPEC-004 §10 п.4: the retry that fixed a 502 is a request the turn paid for.

    ``llm_calls`` used to be ``len(usages)``, so a turn whose first attempt failed and the
    second succeeded read as one call — a budget that cannot see the retry it exists to
    bound (050). The attempt hook is on the single-request boundary, so both land.
    """
    llm = _FlakyLLM()
    harness = Harness(llm=llm)

    with turn_token_usage() as tokens:
        completion = await harness.call_llm(_RETRY_CONFIG, [ChatMessage(role="user", content="hi")])
        fields = tokens.as_log_fields()

    assert completion.content == "{}"
    assert llm.calls == 2
    assert fields["llm_calls"] == 2


class _SilentlyTimedOutLLM(_FakeLLMPort):
    """Raises a provider timeout whose ``str()`` is empty — the 20.11.2026 cold start.

    ``httpx``/``openai`` timeouts carry no message, so the first real turn of the stack
    logged ``LLM call failed after 1 attempts: `` and the 10 s classifier ceiling could
    only be inferred from ``duration_ms=10198`` (turn ``e2f7a961``).
    """

    def __init__(self) -> None:
        self.calls = 0

    async def generate(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: object = None,
        timeout_seconds: float | None = None,
        **_controls: object,
    ) -> LLMCompletion:
        _ = messages, model, temperature, max_tokens, response_format, response_model, timeout_seconds, _controls
        self.calls += 1
        raise TimeoutError


@pytest.mark.asyncio()
async def test_llm_failure_names_the_type_when_the_provider_says_nothing() -> None:
    """A message-less exception must still tell an operator which failure happened."""
    llm = _SilentlyTimedOutLLM()
    harness = Harness(llm=llm)
    config = _CONFIG.model_copy(update={"max_retries": 1})

    with pytest.raises(AgentExecutionError) as excinfo:
        await harness.call_llm(config, [ChatMessage(role="user", content="hi")])

    # Not "…attempts: " with a dangling colon: the type is the only evidence the provider
    # left behind, and one attempt is all this config is allowed to spend.
    assert str(excinfo.value).endswith("attempts: TimeoutError: <no message>"), str(excinfo.value)
    assert llm.calls == 1


def test_describe_llm_error_never_returns_a_bare_suffix() -> None:
    """Helper contract: ``type: text``, ``type: <no message>``, or ``unknown`` — nothing else."""
    from palatium_ai.application.agents.harness import _describe_llm_error

    assert _describe_llm_error(RuntimeError("upstream returned 502")) == "RuntimeError: upstream returned 502"
    assert _describe_llm_error(TimeoutError()) == "TimeoutError: <no message>"
    assert _describe_llm_error(TimeoutError("  ")) == "TimeoutError: <no message>"
    assert _describe_llm_error(None) == "unknown"


class _TimeoutCapturingLLM(_FakeLLMPort):
    """Records the per-call ceiling the harness handed to the provider."""

    def __init__(self) -> None:
        self.timeouts: list[float | None] = []

    async def generate(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: object = None,
        timeout_seconds: float | None = None,
        **_controls: object,
    ) -> LLMCompletion:
        _ = messages, model, temperature, max_tokens, response_format, response_model, _controls
        self.timeouts.append(timeout_seconds)
        return LLMCompletion(
            content="{}",
            model="tier-small",
            usage=LLMUsage(prompt_tokens=10, completion_tokens=2, total_tokens=12),
        )


@pytest.mark.asyncio()
async def test_intent_classifier_gives_a_cold_provider_its_whole_turn_budget() -> None:
    """The classifier must not be cut at 10 s: that is what broke the first real turn.

    Turn ``e2f7a961`` (20.11.2026, 13:02:39→13:02:49) spent exactly 10 s on a cold
    gateway call and then failed with an empty message, while the next warm call
    answered in 7.5 s. Asserting the *effective* ceiling (not the constant) keeps this
    from silently regressing when the config or the dynamic formula changes.
    """
    from palatium_ai.application.agents.intent_classifier import INTENT_CLASSIFIER_CONFIG

    llm = _TimeoutCapturingLLM()
    harness = Harness(llm=llm)

    await harness.call_llm(
        INTENT_CLASSIFIER_CONFIG,
        [ChatMessage(role="user", content="привет")],
        max_tokens=512,
    )

    assert llm.timeouts == [float(INTENT_CLASSIFIER_CONFIG.timeout_seconds)]
    ceiling = INTENT_CLASSIFIER_CONFIG.llm_call_timeout_seconds
    assert ceiling is not None
    assert ceiling >= INTENT_CLASSIFIER_CONFIG.timeout_seconds
    assert INTENT_CLASSIFIER_CONFIG.max_retries == 1


@pytest.mark.asyncio()
async def test_a_final_llm_failure_still_writes_an_attempt_line() -> None:
    """Runbook §3.17b sends a reader to ``llm.attempt_failed``; one-attempt agents had none.

    On 20.11.2026 the classifier failed its only attempt and the log held just
    ``duration_ms=10198`` plus ``LLM call failed after 1 attempts: `` — no ``error_type``
    and no ``retrying`` flag, so "cold gateway" and "slow completion" looked identical.
    The line now exists for the attempt that ends the call, with ``retrying=False``.
    """
    from structlog.testing import capture_logs

    llm = _SilentlyTimedOutLLM()
    harness = Harness(llm=llm)
    config = _CONFIG.model_copy(update={"max_retries": 1})

    with capture_logs() as logs, pytest.raises(AgentExecutionError):
        await harness.call_llm(config, [ChatMessage(role="user", content="hi")])

    failures = [entry for entry in logs if entry.get("event") == "llm.attempt_failed"]
    assert len(failures) == 1, failures
    failure = failures[0]
    assert failure["retrying"] is False
    assert failure["error_type"] == "TimeoutError"
    assert failure["attempt"] == 1
    assert failure["max_retries"] == 1
    assert failure["agent_role"] == "intent_classifier"
