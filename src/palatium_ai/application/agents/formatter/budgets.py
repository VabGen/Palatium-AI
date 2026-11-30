# src/palatium_ai/application/agents/formatter/budgets.py

"""Formatter completion token budgets — the ceiling *is* the policy table (ADR-0015 §5).

``max_tokens`` is an upper bound, not a spend. A local ``chars → tokens`` estimate used
to narrow it from the draft length, and grounded JSON is roughly twice the draft (every
claim repeats its quote), so the first attempt stopped at ``finish_reason=length`` and a
full extra network round was spent on the repair (F1: 1 654 requested where the profile
ceiling was 4 096; the successful repair then spent 1 637 tokens on the real body).
The ceiling therefore comes straight from ``orchestration/policy.yaml`` per output
profile — one source of truth, measured with ``scripts/measure_completion_budget.py``.
"""

from __future__ import annotations

from palatium_ai.application.agents.formatter.config import FORMATTER_MIN_COMPLETION_TOKENS
from palatium_ai.application.orchestration.policy import (
    completion_budget,
    repair_completion_ceiling,
)
from palatium_ai.domain.llm.models import LLMCompletion, completion_outcome
from palatium_ai.domain.policies.types import COMPLETION_PROFILE_DEFAULT, CompletionProfile


def formatter_max_tokens(*, profile: CompletionProfile = COMPLETION_PROFILE_DEFAULT) -> int:
    """Completion budget for one Formatter call: exactly the profile ceiling (F1).

    No payload/output estimate: it was a second policy that could only disagree with the
    table, and its disagreement is what truncated the answer.
    """
    return _profile_ceiling(profile)


def repair_max_tokens(previous: int, *, truncated: bool) -> int:
    """Repair budget, escalated from the attempt that just failed (C21, C22).

    On a length stop the previous ceiling was proven too small, so the next attempt gets
    double — capped by the table's repair ceiling. ``policy.yaml`` documents
    ``repair_ceiling_tokens`` as "the cap for the one repair attempt after a length stop",
    i.e. a bound on growth, not on a schema error.

    ``previous`` is the budget the failed attempt actually had, so two truncations in a
    row ask 2× then 4× instead of 2× twice (F7).

    A non-truncated failure keeps that budget unchanged: a schema error is not a size
    problem, and lowering it below the profile ceiling would only pay for the same defect
    twice.
    """
    if not truncated:
        return previous
    ceiling = _repair_ceiling()
    return min(max(previous * 2, min(FORMATTER_MIN_COMPLETION_TOKENS, ceiling)), ceiling)


def was_truncated(completion: LLMCompletion) -> bool:
    """True when the provider stopped at a token ceiling (typed, not a guess)."""
    return completion_outcome(completion.finish_reason) == "incomplete"


def _profile_ceiling(profile: CompletionProfile) -> int:
    return completion_budget(profile)


def _repair_ceiling() -> int:
    return repair_completion_ceiling()


__all__ = ["formatter_max_tokens", "repair_max_tokens", "was_truncated"]
