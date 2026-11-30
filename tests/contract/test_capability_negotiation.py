# tests/contract/test_capability_negotiation.py

"""SPEC-006 §8: матрица «модель поддерживает / не поддерживает» ось запроса.

Контракт события ровно тот, что в Gherkin §7: одинаковый набор дропов даёт
``llm.params.negotiated`` с ``dropped=[...]`` и ``reason``, а факты о модели берутся из
существующих владельцев (``model_registry`` / ``get_tier_model_specs``), а не из второй
таблицы чисел.
"""

from __future__ import annotations

import pytest

from palatium_ai.core.finops.pricing import get_tier_model_specs
from palatium_ai.core.observability.llm_negotiation import (
    report_negotiation,
    reset_process_negotiation_dedupe,
    turn_llm_negotiation,
)
from palatium_ai.core.types.model_registry import context_limit_tokens
from palatium_ai.infrastructure.llm.capabilities import (
    AXIS_REASONING_EFFORT,
    AXIS_RESPONSE_FORMAT,
    AXIS_VERBOSITY,
    LLMParams,
    ModelCaps,
    caps_for_provider,
    negotiate,
)

_CAPS_REASONING = ModelCaps(
    tier="frontier",
    resolved_model="anthropic/claude-opus",
    supports_reasoning_effort=True,
    supports_verbosity=False,
    supports_json_schema=True,
    context_limit_tokens=200_000,
    max_output_tokens=32_000,
)
_CAPS_BARE = ModelCaps(
    tier="fast",
    resolved_model="openai/tier-small",
    supports_reasoning_effort=False,
    supports_verbosity=False,
    supports_json_schema=False,
    context_limit_tokens=32_000,
    max_output_tokens=8_192,
)


def test_supported_axes_pass_through_untouched() -> None:
    applied, dropped = negotiate(
        _CAPS_REASONING,
        LLMParams(reasoning_effort="high", response_format_json_schema=True),
    )

    assert applied.reasoning_effort == "high"
    assert applied.response_format_json_schema is True
    assert dropped == ()


def test_unsupported_axes_are_reported_by_name_in_fixed_order() -> None:
    applied, dropped = negotiate(
        _CAPS_BARE,
        LLMParams(reasoning_effort="high", verbosity="low", response_format_json_schema=True),
    )

    assert applied == LLMParams()
    assert dropped == (AXIS_REASONING_EFFORT, AXIS_VERBOSITY, AXIS_RESPONSE_FORMAT)


def test_one_unsupported_axis_does_not_drop_the_supported_one() -> None:
    applied, dropped = negotiate(
        _CAPS_REASONING,
        LLMParams(reasoning_effort="medium", verbosity="high"),
    )

    assert applied.reasoning_effort == "medium"
    assert applied.verbosity is None
    assert dropped == (AXIS_VERBOSITY,)


@pytest.mark.parametrize("effort", ("high", "turbo", ""))
def test_unknown_value_is_dropped_even_when_model_supports_the_axis(effort: str) -> None:
    applied, dropped = negotiate(_CAPS_REASONING, LLMParams(reasoning_effort=effort))

    if effort == "high":
        assert applied.reasoning_effort == "high"
        assert dropped == ()
        return
    assert applied.reasoning_effort is None
    assert dropped == (AXIS_REASONING_EFFORT,)


def test_caps_read_existing_owners_instead_of_a_second_table() -> None:
    caps = caps_for_provider("openai", "openai/tier-mid", model_tier="mid")

    assert caps.tier == "standard"
    assert caps.context_limit_tokens == context_limit_tokens(model_tier="mid")
    assert caps.max_output_tokens == get_tier_model_specs()["openai/tier-mid"]["max_output_tokens"]
    # gateway/openai не измерены как принимающие effort — ось не объявляется поддержанной.
    assert caps.supports_reasoning_effort is False
    assert caps.supports_verbosity is True


def test_unknown_alias_reports_zero_output_limit_instead_of_inventing_one() -> None:
    caps = caps_for_provider("gateway", "openai/unregistered", model_tier="small")

    assert caps.max_output_tokens == 0


def test_negotiated_event_is_logged_once_per_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[dict[str, object]] = []

    def _fake_info(event: str, **kwargs: object) -> None:
        events.append({"event": event, **kwargs})

    monkeypatch.setattr("palatium_ai.core.observability.llm_negotiation.logger.info", _fake_info)
    reset_process_negotiation_dedupe()

    with turn_llm_negotiation():
        first = report_negotiation(
            provider="gateway",
            model="openai/tier-mid",
            requested={AXIS_REASONING_EFFORT: "high"},
            applied={AXIS_REASONING_EFFORT: None},
            dropped=(AXIS_REASONING_EFFORT,),
            reason="unsupported_by_provider",
        )
        repeat = report_negotiation(
            provider="gateway",
            model="openai/tier-mid",
            requested={AXIS_REASONING_EFFORT: "high"},
            applied={AXIS_REASONING_EFFORT: None},
            dropped=(AXIS_REASONING_EFFORT,),
            reason="unsupported_by_provider",
        )

    assert first is True
    assert repeat is False
    assert len(events) == 1
    assert events[0]["event"] == "llm.params.negotiated"
    assert events[0]["dropped"] == [AXIS_REASONING_EFFORT]
    assert events[0]["reason"] == "unsupported_by_provider"


def test_new_turn_reports_the_same_dropped_set_again(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[dict[str, object]] = []

    def _fake_info(event: str, **kwargs: object) -> None:
        events.append({"event": event, **kwargs})

    monkeypatch.setattr("palatium_ai.core.observability.llm_negotiation.logger.info", _fake_info)
    reset_process_negotiation_dedupe()

    for _ in range(2):
        with turn_llm_negotiation():
            report_negotiation(
                provider="gateway",
                model="openai/tier-mid",
                requested={AXIS_REASONING_EFFORT: "high"},
                applied={AXIS_REASONING_EFFORT: None},
                dropped=(AXIS_REASONING_EFFORT,),
                reason="unsupported_by_provider",
            )

    assert len(events) == 2


def test_no_dropped_axes_means_no_event(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[dict[str, object]] = []
    monkeypatch.setattr(
        "palatium_ai.core.observability.llm_negotiation.logger.info",
        lambda event, **kwargs: events.append({"event": event, **kwargs}),
    )

    with turn_llm_negotiation():
        logged = report_negotiation(
            provider="openai",
            model="openai/tier-mid",
            requested={AXIS_REASONING_EFFORT: "high"},
            applied={AXIS_REASONING_EFFORT: "high"},
            dropped=(),
            reason="unsupported_by_provider",
        )

    assert logged is False
    assert events == []


def test_the_negotiated_event_carries_requested_and_applied_params(monkeypatch: pytest.MonkeyPatch) -> None:
    """C5: the reader must see both sides — ``requested=high`` next to ``dropped=[...]`` was a guess.

    The harness printed the requested effort 1.1 ms before the adapter reported the drop;
    nothing in either line said what the provider actually received.
    """
    events: list[dict[str, object]] = []
    monkeypatch.setattr(
        "palatium_ai.core.observability.llm_negotiation.logger.info",
        lambda event, **kwargs: events.append({"event": event, **kwargs}),
    )
    reset_process_negotiation_dedupe()

    with turn_llm_negotiation():
        report_negotiation(
            provider="gateway",
            model="openai/tier-mid",
            requested={AXIS_REASONING_EFFORT: "high", AXIS_VERBOSITY: None},
            applied={AXIS_REASONING_EFFORT: None, AXIS_VERBOSITY: None},
            dropped=(AXIS_REASONING_EFFORT,),
            reason="unsupported_by_provider",
        )

    assert len(events) == 1
    event = events[0]
    assert event["requested_params"] == {AXIS_REASONING_EFFORT: "high", AXIS_VERBOSITY: None}
    assert event["applied_params"] == {AXIS_REASONING_EFFORT: None, AXIS_VERBOSITY: None}
    assert event["dropped"] == [AXIS_REASONING_EFFORT]


def test_a_dropped_axis_must_be_requested_and_not_applied() -> None:
    """No post-hoc drops: a name in ``dropped`` has to be evidenced by the two payloads."""
    with pytest.raises(ValueError, match="dropped"):
        report_negotiation(
            provider="gateway",
            model="openai/tier-mid",
            requested={AXIS_REASONING_EFFORT: None},
            applied={AXIS_REASONING_EFFORT: None},
            dropped=(AXIS_REASONING_EFFORT,),
            reason="unsupported_by_provider",
        )


def test_an_axis_that_is_still_applied_cannot_be_reported_as_dropped() -> None:
    with pytest.raises(ValueError, match="dropped"):
        report_negotiation(
            provider="gateway",
            model="openai/tier-mid",
            requested={AXIS_REASONING_EFFORT: "high"},
            applied={AXIS_REASONING_EFFORT: "high"},
            dropped=(AXIS_REASONING_EFFORT,),
            reason="unsupported_by_provider",
        )
