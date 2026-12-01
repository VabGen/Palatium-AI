"""ContextualizerPolicy — LLM rewrite for prior-dependent kinds and elliptical follow-ups."""

from palatium_ai.domain.policies import ContextualizerPolicy
from palatium_ai.domain.types.axes import SUBSTANTIVE_USER_PAYLOAD_CHARS


def test_skip_without_assistant_prior() -> None:
    decision = ContextualizerPolicy.decide(
        has_assistant_prior=False,
        task_kind="knowledge_request",
        requires_mcp=False,
    )
    assert decision.invoke_llm is False


def test_skip_long_social_with_prior() -> None:
    """A long self-contained social ask still skips Continuity (latency contract)."""
    decision = ContextualizerPolicy.decide(
        has_assistant_prior=True,
        task_kind="social_conversation",
        requires_mcp=False,
        user_text_chars=SUBSTANTIVE_USER_PAYLOAD_CHARS + 10,
    )
    assert decision.invoke_llm is False
    assert decision.reason == "self_contained:social_conversation"


def test_invoke_elliptical_social_with_prior() -> None:
    """Short follow-up after prior is never self-contained — Continuity must bind it (055).

    Live 2026-12-01: bare one-token moves / «продолжай» on social pass-through forgot
    the shared activity. Length is structural; no phrase list.
    """
    decision = ContextualizerPolicy.decide(
        has_assistant_prior=True,
        task_kind="social_conversation",
        requires_mcp=False,
        user_text_chars=12,
    )
    assert decision.invoke_llm is True
    assert decision.reason == "elliptical_follow_up"


def test_invoke_elliptical_capability_with_prior() -> None:
    decision = ContextualizerPolicy.decide(
        has_assistant_prior=True,
        task_kind="capability_discovery",
        requires_mcp=False,
        user_text_chars=8,
    )
    assert decision.invoke_llm is True
    assert decision.reason == "elliptical_follow_up"


def test_invoke_elliptical_compose_with_prior() -> None:
    """Compose is self-contained only when the ask is complete; short = bind prior."""
    decision = ContextualizerPolicy.decide(
        has_assistant_prior=True,
        task_kind="knowledge_request",
        requires_mcp=False,
        candidate_capabilities=("compose",),
        user_text_chars=9,
    )
    assert decision.invoke_llm is True
    assert decision.reason == "elliptical_follow_up"


def test_skip_capability_discovery_with_prior_when_substantive() -> None:
    decision = ContextualizerPolicy.decide(
        has_assistant_prior=True,
        task_kind="capability_discovery",
        requires_mcp=False,
        user_text_chars=SUBSTANTIVE_USER_PAYLOAD_CHARS,
    )
    assert decision.invoke_llm is False


def test_skip_compose_knowledge_with_prior_when_substantive() -> None:
    decision = ContextualizerPolicy.decide(
        has_assistant_prior=True,
        task_kind="knowledge_request",
        requires_mcp=False,
        candidate_capabilities=("compose",),
        user_text_chars=SUBSTANTIVE_USER_PAYLOAD_CHARS,
    )
    assert decision.invoke_llm is False
    assert decision.reason == "self_contained:compose"


def test_invoke_for_knowledge_with_prior() -> None:
    decision = ContextualizerPolicy.decide(
        has_assistant_prior=True,
        task_kind="knowledge_request",
        requires_mcp=False,
    )
    assert decision.invoke_llm is True


def test_invoke_when_requires_mcp() -> None:
    decision = ContextualizerPolicy.decide(
        has_assistant_prior=True,
        task_kind="social_conversation",
        requires_mcp=True,
    )
    assert decision.invoke_llm is True


def test_invoke_unknown_task_kind_with_prior() -> None:
    decision = ContextualizerPolicy.decide(
        has_assistant_prior=True,
        task_kind=None,
        requires_mcp=False,
    )
    assert decision.invoke_llm is True


def test_missing_user_text_chars_keeps_legacy_social_skip() -> None:
    """Callers that omit length keep the pre-elliptical contract (safe default)."""
    decision = ContextualizerPolicy.decide(
        has_assistant_prior=True,
        task_kind="social_conversation",
        requires_mcp=False,
    )
    assert decision.invoke_llm is False
    assert decision.reason == "self_contained:social_conversation"
