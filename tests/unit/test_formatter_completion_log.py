"""``formatter.completion`` is the only input of the completion-budget calibration.

``scripts/measure_completion_budget.py --check`` turns this line into the p95 table and
into the latency gate of ``policy.yaml``. A field that is missing here becomes a gate
that can never fire — the same silent-instrument defect the audit found for embeddings
(a two-word event name the filter dropped). These tests pin the payload, the level
(a length stop must be a warning), and ``duration_ms``, which is the latency gate's
only input.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from palatium_ai.application.agents.formatter import agent as formatter_agent
from palatium_ai.domain.llm.models import LLMCompletion, LLMUsage


class _SpyLogger:
    """Records ``(level, event, kwargs)`` without depending on structlog's global filter."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, object]]] = []

    def info(self, event: str, **kwargs: object) -> None:
        self.calls.append(("info", event, kwargs))

    def warning(self, event: str, **kwargs: object) -> None:
        self.calls.append(("warning", event, kwargs))


@pytest.fixture()
def spy(monkeypatch: pytest.MonkeyPatch) -> _SpyLogger:
    recorder = _SpyLogger()
    monkeypatch.setattr(formatter_agent, "logger", recorder)
    return recorder


def _completion(*, content_chars: int, completion_tokens: int, finish_reason: str) -> LLMCompletion:
    return LLMCompletion(
        content="x" * content_chars,
        model="tier-small",
        usage=LLMUsage(completion_tokens=completion_tokens),
        finish_reason=finish_reason,
    )


def test_a_length_stop_is_a_warning_carrying_every_calibration_field(spy: _SpyLogger) -> None:
    """The 21.11 truncation: ``max_tokens`` == ``completion_tokens`` and the answer is cut."""
    formatter_agent._log_formatter_completion(
        task_id=uuid4(),
        profile="analysis",
        max_tokens=1654,
        completion=_completion(content_chars=5194, completion_tokens=1654, finish_reason="length"),
        outcome="incomplete",
        duration_ms=31000.04,
    )

    level, event, fields = spy.calls[0]
    assert (level, event) == ("warning", "formatter.completion")
    assert fields["completion_profile"] == "analysis"
    assert fields["max_tokens"] == 1654
    assert fields["completion_tokens"] == 1654
    assert fields["content_chars"] == 5194
    assert fields["finish_reason"] == "length"
    assert fields["outcome"] == "incomplete"
    assert fields["truncated"] is True
    assert fields["duration_ms"] == 31000.0


def test_a_normal_stop_is_info_and_carries_latency(spy: _SpyLogger) -> None:
    formatter_agent._log_formatter_completion(
        task_id=uuid4(),
        profile="prose",
        max_tokens=768,
        completion=_completion(content_chars=200, completion_tokens=90, finish_reason="stop"),
        outcome="valid",
        duration_ms=1234.56,
    )

    level, event, fields = spy.calls[0]
    assert (level, event) == ("info", "formatter.completion")
    assert fields["truncated"] is False
    assert fields["duration_ms"] == 1234.6


def test_an_attempt_without_a_completion_still_reports_the_typed_reason(spy: _SpyLogger) -> None:
    """A refused ``json_schema`` call has no completion: ``unknown``, not a fabricated ``stop``."""
    formatter_agent._log_formatter_completion(
        task_id=uuid4(),
        profile="default",
        max_tokens=1024,
        completion=None,
        outcome="unsupported",
    )

    level, _, fields = spy.calls[0]
    assert level == "info"
    assert fields["finish_reason"] == "unknown"
    assert fields["completion_tokens"] == 0
    assert fields["truncated"] is False
    # The key is always present so the table's schema does not depend on the branch.
    assert fields["duration_ms"] is None
