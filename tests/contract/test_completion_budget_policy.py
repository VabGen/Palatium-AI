"""Completion budget: the ceiling is a measured table, not a constant (ADR-0015 §5, I9/I18).

Two things are pinned here, because either one alone would let the incident return:

* the *table* — every profile has a ceiling, the order is monotone, `default` is the
  widest, nothing exceeds the repair cap, and a broken table is a boot error;
* the *resolver* — which profile a turn asks for, in the documented precedence.

The numbers themselves are the owner's 2026-11-21 reference ceilings; replacing them is
a measured change (`scripts/measure_completion_budget.py`), and this test is what makes a
silent substitution visible.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
import yaml

from palatium_ai.application.agents.formatter.budgets import formatter_max_tokens
from palatium_ai.application.orchestration import policy
from palatium_ai.domain.policies.completion_budget import resolve_completion_profile
from palatium_ai.domain.policies.types import COMPLETION_PROFILES, CompletionProfile

#: Owner's reference ceilings, 2026-11-21 — the numbers the calibration tool must confirm
#: or replace with ``p95 × 1.5``.
REFERENCE_CEILINGS: dict[CompletionProfile, int] = {
    "prose": 768,
    "extraction": 3072,
    "analysis": 4096,
    "comparison": 4096,
    "procedural_drafting": 8192,
    "default": 8192,
}


def _raw() -> dict[str, Any]:
    loaded: Any = yaml.safe_load(policy.DEFAULT_POLICY_PATH.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _rejects(mutate: Callable[[dict[str, Any]], None], *, mentions: str) -> None:
    raw = _raw()
    mutate(raw)
    table = policy.PolicyTable.model_validate(raw)
    with pytest.raises(policy.PolicyViolationError) as caught:
        policy.validate_policy(table)
    assert mentions in str(caught.value), f"the message must name the profile and the rule: {caught.value}"


def test_the_shipped_table_is_the_reference_table() -> None:
    shipped = policy.shipped_policy().completion_budget

    ceilings = {name: row.max_completion_tokens for name, row in shipped.profiles.items()}
    assert ceilings == REFERENCE_CEILINGS
    assert shipped.p95_multiplier == 1.5
    assert shipped.latency_reference_ms == 25000
    assert shipped.repair_ceiling_tokens == 8192


def test_every_profile_has_a_ceiling_and_the_order_is_monotone() -> None:
    """A shorter output must never be allowed more tokens than a longer one."""
    ceilings = [completion_budget(name) for name in COMPLETION_PROFILES if name != "default"]

    assert set(COMPLETION_PROFILES) <= set(policy.shipped_policy().completion_budget.profiles)
    assert ceilings == sorted(ceilings), "prose ≤ extraction ≤ analysis ≤ comparison ≤ procedural_drafting"
    assert completion_budget("default") == max(completion_budget(name) for name in COMPLETION_PROFILES)


def test_a_missing_profile_is_a_boot_error() -> None:
    _rejects(lambda raw: raw["completion_budget"]["profiles"].pop("prose"), mentions="missing profiles")


def test_a_narrow_profile_cannot_outrank_a_wider_one() -> None:
    _rejects(
        lambda raw: raw["completion_budget"]["profiles"]["prose"].update({"max_completion_tokens": 9000}),
        mentions="must not exceed",
    )


def test_no_profile_may_exceed_the_repair_ceiling() -> None:
    """The one repair attempt doubles a truncated budget; it must fit under the cap."""
    _rejects(
        lambda raw: raw["completion_budget"].update({"repair_ceiling_tokens": 4000}),
        mentions="repair_ceiling_tokens",
    )


@pytest.mark.parametrize(
    "kwargs, expected",
    (
        ({"task_kind": "social_conversation"}, "prose"),
        ({"task_kind": "identity_question"}, "prose"),
        ({"task_kind": "clarification_needed"}, "prose"),
        ({"task_kind": "knowledge_request", "style_hint": "social_reply"}, "prose"),
        ({"task_kind": "knowledge_request", "style_hint": "clarify_open"}, "prose"),
        ({"task_kind": "knowledge_request", "capabilities": ("verbatim_extraction",)}, "extraction"),
        ({"task_kind": "knowledge_request", "style_hint": "document_generation"}, "procedural_drafting"),
        ({"task_kind": "knowledge_request", "shape": "document_analysis"}, "analysis"),
        ({"task_kind": "knowledge_request", "shape": "comparison_table"}, "comparison"),
        ({"task_kind": "knowledge_request", "shape": "prose"}, "prose"),
        ({"task_kind": "knowledge_request"}, "default"),
    ),
)
def test_the_resolver_precedence_is_the_documented_one(kwargs: dict[str, Any], expected: str) -> None:
    assert resolve_completion_profile(**kwargs) == expected


def test_a_drafting_hint_wins_over_a_shape() -> None:
    """A drafted order with a comparison table inside is still a drafted order."""
    assert (
        resolve_completion_profile(
            shape="comparison_table",
            task_kind="knowledge_request",
            style_hint="content_generation",
        )
        == "procedural_drafting"
    )


def test_a_bodyless_kind_wins_over_every_other_axis() -> None:
    """A greeting labelled ``document_analysis`` is still one sentence."""
    assert (
        resolve_completion_profile(
            shape="document_analysis",
            task_kind="social_conversation",
            style_hint="document_generation",
            capabilities=("verbatim_extraction",),
        )
        == "prose"
    )


@pytest.mark.parametrize("profile", COMPLETION_PROFILES)
def test_the_formatter_requests_exactly_its_profile_ceiling(profile: CompletionProfile) -> None:
    """F1: no local chars→tokens estimate may narrow the ceiling.

    ``max_tokens`` is an upper bound, not a spend; the previous estimate asked 1 654
    tokens for a grounded JSON body that needed 1 637 at the *successful* repair, and
    the truncated first attempt cost a whole extra network round.
    """
    requested = formatter_max_tokens(profile=profile)

    assert requested == completion_budget(profile)


def completion_budget(profile: CompletionProfile) -> int:
    return policy.completion_budget(profile)
