"""Formatter completion budgets — the ceiling is the policy table, not a constant (ADR-0015).

The two cleanup contracts at the top are the part of the legacy ``mechanical_cleanup``
behaviour that the model input has always relied on; the fence-aware cases live with
F6 in ``test_formatter_cleanup_preservation.py``.
"""

from __future__ import annotations

from palatium_ai.application.agents.formatter.agent import formatter_max_tokens
from palatium_ai.application.agents.formatter.cleanup import mechanical_cleanup
from palatium_ai.application.orchestration.policy import completion_budget, repair_completion_ceiling


def test_mechanical_cleanup_strips_trailing_and_collapses_blanks() -> None:
    raw = "line one  \n\n\n\nline two\t\n"
    assert mechanical_cleanup(raw) == "line one\n\nline two"


def test_mechanical_cleanup_closes_unclosed_fence() -> None:
    raw = "before\n```python\nprint(1)\n"
    cleaned = mechanical_cleanup(raw)
    assert cleaned.endswith("```")
    assert cleaned.count("```") == 2


def test_formatter_requests_the_profile_ceiling_not_a_char_estimate() -> None:
    """F1: the estimate asked 1 654 tokens where the ``analysis`` ceiling was 4 096.

    The budget is the *ceiling* of the chosen profile — a `max_tokens` value is an upper
    bound, not a spend, so narrowing it from a local chars→tokens guess only truncated
    grounded JSON (which is ~2× the draft because every claim is repeated in its quote).
    """
    from palatium_ai.domain.policies.types import COMPLETION_PROFILES

    for profile in COMPLETION_PROFILES:
        assert formatter_max_tokens(profile=profile) == completion_budget(profile)


def test_a_small_payload_does_not_shrink_the_budget() -> None:
    """The removed estimate was the binding constraint, not the profile ceiling."""
    assert formatter_max_tokens(profile="analysis") == completion_budget("analysis")
    assert formatter_max_tokens(profile="analysis") > 2_500


def test_repair_max_tokens_doubles_on_truncation() -> None:
    from palatium_ai.application.agents.formatter.agent import _repair_max_tokens

    assert _repair_max_tokens(1_024, truncated=False) == 1_024
    assert _repair_max_tokens(1_024, truncated=True) == 2_048
    # Doubling a base above half the ceiling is clamped to the table's repair ceiling.
    above_half_ceiling = repair_completion_ceiling() // 2 + 1
    assert _repair_max_tokens(above_half_ceiling, truncated=True) == repair_completion_ceiling()
