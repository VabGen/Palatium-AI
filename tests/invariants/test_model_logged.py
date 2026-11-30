# tests/invariants/test_model_logged.py

"""SPEC-006 §8 / §1: `harness.llm_call model=None` больше не воспроизводится.

Инвариант наблюдаемости: на месте вызова модель известна. Если её нет в конфиге агента,
её обязан назвать адаптер (`LLMPort.resolved_model`), потому что он уже разрешил алиас.
`completion.model` — ответ провайдера и может отличаться при фолбэке; он инвариант не
закрывает, поэтому проверяется именно событие до вызова.
"""

from __future__ import annotations

import pytest

from palatium_ai.application.agents.harness import Harness
from palatium_ai.domain.agents.agent_config import AgentConfig
from palatium_ai.domain.llm.models import ChatMessage
from palatium_ai.infrastructure.llm.capabilities import caps_for_provider
from palatium_ai.infrastructure.llm.litellm_adapter import LiteLLMAdapter
from tests.conftest import FakeLLMPort


def _capture_llm_call(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []

    def _fake_debug(event: str, **kwargs: object) -> None:
        if event == "harness.llm_call":
            events.append({"event": event, **kwargs})

    monkeypatch.setattr("palatium_ai.application.agents.harness.logger.debug", _fake_debug)
    return events


@pytest.mark.asyncio()
async def test_agent_without_explicit_model_logs_the_port_resolved_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Базовый случай дефекта: `AgentConfig.llm_model is None`, а модель всё равно видна."""
    llm = FakeLLMPort("ok", model="openai/tier-mid")
    harness = Harness(llm=llm)
    config = AgentConfig(name="t", role="researcher", model_tier="mid")
    assert config.llm_model is None
    events = _capture_llm_call(monkeypatch)

    await harness.call_llm(config, [ChatMessage(role="user", content="hi")])

    assert len(events) == 1
    assert events[0]["model"] == "openai/tier-mid"
    assert events[0]["model"] is not None


@pytest.mark.asyncio()
async def test_explicit_agent_model_wins_over_port_default(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = FakeLLMPort("ok", model="openai/tier-small")
    harness = Harness(llm=llm)
    config = AgentConfig(
        name="t",
        role="researcher",
        model_tier="frontier",
        llm_model="anthropic/claude-opus",
    )
    events = _capture_llm_call(monkeypatch)

    await harness.call_llm(config, [ChatMessage(role="user", content="hi")])

    assert events[0]["model"] == "anthropic/claude-opus"


@pytest.mark.asyncio()
async def test_streaming_call_logs_a_model_too(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = FakeLLMPort("ok", model="openai/tier-frontier")
    harness = Harness(llm=llm)
    config = AgentConfig(name="t", role="formatter", model_tier="frontier")
    events = _capture_llm_call(monkeypatch)

    await harness.call_llm_stream(config, [ChatMessage(role="user", content="hi")])

    assert events, "streaming path must log harness.llm_call"
    assert all(event["model"] not in (None, "") for event in events)


def test_production_adapters_expose_a_resolved_model() -> None:
    """Порт обязан называть модель; проверяются прод-адаптеры, а не double-порты."""
    from pydantic import SecretStr

    from palatium_ai.core.config.llm.gateway import GatewayLLMConfig

    adapter = LiteLLMAdapter(
        GatewayLLMConfig(
            api_key=SecretStr("k"),
            default_model="tier-mid",
            base_url="http://gateway.example/v1",
        )
    )

    assert adapter.resolved_model
    assert "tier-mid" in adapter.resolved_model


def test_caps_are_built_from_the_same_resolved_model() -> None:
    """Модель в спане/логе и модель в `ModelCaps` — один и тот же идентификатор."""
    caps = caps_for_provider("gateway", "openai/tier-mid", model_tier="mid")

    assert caps.resolved_model == "openai/tier-mid"
