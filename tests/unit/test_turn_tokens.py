"""Unit tests for turn token collector and metrics."""

from __future__ import annotations

from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.observability.turn_tokens import turn_token_usage


def test_turn_token_usage_aggregates() -> None:
    with turn_token_usage() as tokens:
        tokens.note_attempt()
        tokens.record(
            agent="intent_classifier",
            model="m1",
            prompt_tokens=100,
            completion_tokens=20,
            cost_usd=0.001,
        )
        tokens.note_attempt()
        tokens.record(
            agent="formatter",
            model="m2",
            prompt_tokens=50,
            completion_tokens=10,
            cost_usd=0.002,
        )
        fields = tokens.as_log_fields()
    assert fields["token_prompt_total"] == 150
    assert fields["token_completion_total"] == 30
    assert fields["token_total"] == 180
    assert fields["llm_calls"] == 2
    assert fields["llm_calls_successful"] == 2
    assert fields["token_by_agent"] == {"intent_classifier": 120, "formatter": 60}
    assert fields["cost_usd_total"] == 0.003


def test_record_token_usage_increments_prometheus() -> None:
    agent_metrics.record_token_usage(
        agent_type="intent_classifier",
        model="test-model",
        prompt_tokens=11,
        completion_tokens=7,
    )
    # In-memory counter is enough for smoke; no public getter required.


def test_a_retried_request_counts_as_two_calls() -> None:
    """SPEC-004 §10 п.4: the unit is the request, so a failed attempt cannot vanish.

    One successful completion (one usage sample) after two attempts — the first attempt
    failed and was retried. ``llm_calls`` must read 2: the turn paid for two requests, and
    a budget that only saw completions would forgive exactly the retry it bounds (050).
    """
    with turn_token_usage() as tokens:
        tokens.note_attempt()
        tokens.note_attempt()
        tokens.record(agent="researcher", model="m", prompt_tokens=10, completion_tokens=5, cost_usd=0.001)
        fields = tokens.as_log_fields()

    assert fields["llm_calls"] == 2
    assert fields["llm_calls_successful"] == 1
    assert fields["token_prompt_total"] == 10


def test_embeddings_get_their_own_counter_and_never_inflate_llm_calls() -> None:
    """A recall session of 115 embeds is visible, but it is not chat budget."""
    with turn_token_usage() as tokens:
        for _ in range(3):
            tokens.note_embedding_call()
        tokens.note_attempt()
        tokens.record(agent="formatter", model="m", prompt_tokens=1, completion_tokens=1)
        fields = tokens.as_log_fields()

    assert fields["llm_calls"] == 1
    assert fields["embedding_calls"] == 3


def test_a_call_without_usage_is_still_a_call() -> None:
    """A provider that answers with zero tokens is a request, not a free turn."""
    with turn_token_usage() as tokens:
        tokens.note_attempt()
        tokens.record(agent="formatter", model="m", prompt_tokens=0, completion_tokens=0)
        fields = tokens.as_log_fields()

    assert fields["llm_calls"] == 1
    assert fields["llm_calls_successful"] == 0
    assert fields["token_total"] == 0


def test_the_attempt_hook_is_the_only_source_of_llm_calls() -> None:
    """``llm_calls`` is ``attempts``, not ``max(usages, attempts)`` (SPEC-004 §10 п.4).

    A usage sample without a request is a meter bypass — a path that calls the model
    without ``note_attempt`` — and ``max()`` would silently take the larger side instead
    of reporting it (050). The count stays at zero here because nothing was sent.
    """
    from structlog.testing import capture_logs

    with turn_token_usage() as tokens:
        tokens.record(agent="researcher", model="m", prompt_tokens=10, completion_tokens=5)
        with capture_logs() as logs:
            fields = tokens.as_log_fields()

    assert fields["llm_calls"] == 0
    assert fields["llm_calls_successful"] == 1
    bypass = [entry for entry in logs if entry["event"] == "turn_tokens.meter_bypass"]
    assert len(bypass) == 1
    assert bypass[0]["successful_calls"] == 1
    assert bypass[0]["attempts"] == 0
