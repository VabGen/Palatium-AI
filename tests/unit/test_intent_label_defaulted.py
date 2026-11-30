# tests/unit/test_intent_label_defaulted.py

"""T-D9c: substituting a missing ``TaskKind`` is counted — and it is not a degradation.

``_coerce_task_kind`` silently replaces an unusable label with ``knowledge_request`` so the
turn answers instead of asking a canned question (055). That substitution used to be
invisible: a valid JSON envelope without a label looked exactly like a healthy
classification in the metrics. The counter is an *observer*: routing must not change, and
the six degradation reasons must not move — only ``intent_label_defaulted_total{kind}``.

``kind`` is closed by construction (``IntentLabelDefaultedKind``): ``absent`` when the key
is not in the payload, ``unknown`` when a value is present but is not a ``TaskKind``
(including JSON ``null``). The raw label never becomes a metric label or a log field — it
is model text that can echo the user's message (020).
"""

from __future__ import annotations

import json

from typing import Any

from prometheus_client import REGISTRY

from palatium_ai.application.agents.intent_classifier.parsing import parse_classifier_output
from palatium_ai.core.types.w78_observability import INTENT_DEGRADED_REASONS


def _value(name: str, labels: dict[str, str]) -> float:
    return float(REGISTRY.get_sample_value(name, labels) or 0.0)


def _payload(**extra: object) -> str:
    base: dict[str, Any] = {"requires_mcp": False, "confidence": 0.4, "reasoning": "x"}
    base.update(extra)
    return json.dumps(base)


def _defaulted(kind: str) -> float:
    return _value("palatium_intent_label_defaulted_total", {"kind": kind})


def _degraded() -> dict[str, float]:
    return {reason: _value("palatium_intent_degraded_total", {"reason": reason}) for reason in sorted(INTENT_DEGRADED_REASONS)}


def test_a_missing_label_is_counted_as_absent() -> None:
    absent_before = _defaulted("absent")
    unknown_before = _defaulted("unknown")
    degraded_before = _degraded()

    output = parse_classifier_output(_payload())

    assert output.task_kind == "knowledge_request", "the substitution itself must not change (055)"
    assert _defaulted("absent") == absent_before + 1
    assert _defaulted("unknown") == unknown_before, "a missing key is not an unknown value"
    assert _degraded() == degraded_before, "a substituted label is not a classified degradation"


def test_an_unknown_label_is_counted_as_unknown() -> None:
    absent_before = _defaulted("absent")
    unknown_before = _defaulted("unknown")
    degraded_before = _degraded()

    output = parse_classifier_output(_payload(task_kind="banana"))

    assert output.task_kind == "knowledge_request"
    assert _defaulted("unknown") == unknown_before + 1
    assert _defaulted("absent") == absent_before
    assert _degraded() == degraded_before


def test_a_null_label_is_unknown_not_absent() -> None:
    """The key is present, the value is unusable: those are different operator signals."""
    absent_before = _defaulted("absent")
    unknown_before = _defaulted("unknown")

    output = parse_classifier_output(_payload(task_kind=None))

    assert output.task_kind == "knowledge_request"
    assert _defaulted("unknown") == unknown_before + 1
    assert _defaulted("absent") == absent_before


def test_a_valid_label_moves_no_counter() -> None:
    absent_before = _defaulted("absent")
    unknown_before = _defaulted("unknown")
    degraded_before = _degraded()

    output = parse_classifier_output(_payload(task_kind="tool_execution"))

    assert output.task_kind == "tool_execution"
    assert _defaulted("absent") == absent_before
    assert _defaulted("unknown") == unknown_before
    assert _degraded() == degraded_before


def test_the_raw_label_never_becomes_an_exported_label() -> None:
    """020: model text can echo the user's message — only the closed kind is exported."""
    parse_classifier_output(_payload(task_kind="секретная реплика пользователя"))

    from prometheus_client import generate_latest

    text = generate_latest().decode()
    assert "секретная реплика" not in text
