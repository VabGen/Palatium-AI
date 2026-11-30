# tests/invariants/test_i17_unsupported_params_are_not_sent.py

"""I17 — an axis the model does not accept is never sent to the provider (SPEC-006 §5).

The seam is one pure function: ``negotiate`` returns both what may be sent and what was
dropped, and the adapter may only transmit the former. A dropped axis is not an error — it is
a fact about the model — but silently sending it turns every call into a provider warning and
hides the real refusal behind noise (``llm.reasoning_effort.dropped ×107``).

| Seam | Production point | Mutation that must turn this module red |
|---|---|---|
| axis negotiation | ``infrastructure/llm/capabilities.py::negotiate`` | return ``requested`` instead of ``applied`` |
"""

from __future__ import annotations

from palatium_ai.infrastructure.llm.capabilities import (
    AXIS_REASONING_EFFORT,
    AXIS_RESPONSE_FORMAT,
    AXIS_VERBOSITY,
    LLMParams,
    ModelCaps,
    negotiate,
)


def _caps(*, effort: bool, verbosity: bool, json_schema: bool = True) -> ModelCaps:
    return ModelCaps(
        tier="standard",
        resolved_model="tier-mid",
        supports_reasoning_effort=effort,
        supports_verbosity=verbosity,
        supports_json_schema=json_schema,
        context_limit_tokens=128_000,
        max_output_tokens=0,
    )


def test_an_unsupported_axis_is_dropped_not_sent() -> None:
    applied, dropped = negotiate(
        _caps(effort=False, verbosity=False),
        LLMParams(reasoning_effort="high", verbosity="low", response_format_json_schema=True),
    )

    assert applied.reasoning_effort is None, "I17: a dropped axis must not travel"
    assert applied.verbosity is None
    assert dropped == (AXIS_REASONING_EFFORT, AXIS_VERBOSITY)
    assert applied.response_format_json_schema is True, "a supported axis must survive"


def test_an_unknown_value_is_treated_as_unsupported() -> None:
    """The provider would refuse the whole call, not "roughly understand" the value."""
    applied, dropped = negotiate(
        _caps(effort=True, verbosity=True),
        LLMParams(reasoning_effort="ultra", verbosity="shouty"),
    )

    assert applied.reasoning_effort is None
    assert applied.verbosity is None
    assert dropped == (AXIS_REASONING_EFFORT, AXIS_VERBOSITY)


def test_a_refused_schema_is_reported_not_silently_downgraded() -> None:
    applied, dropped = negotiate(
        _caps(effort=True, verbosity=True, json_schema=False),
        LLMParams(response_format_json_schema=True),
    )

    assert applied.response_format_json_schema is False
    assert dropped == (AXIS_RESPONSE_FORMAT,)
