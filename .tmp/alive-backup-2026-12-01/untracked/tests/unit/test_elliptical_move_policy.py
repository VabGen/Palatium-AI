"""Single-token shared-activity moves get a canonical rewrite (no invented letter)."""

from __future__ import annotations

from palatium_ai.domain.policies.elliptical_move import EllipticalMovePolicy
from palatium_ai.domain.policies.spoken_echo import SpokenEchoPolicy


def test_single_token_contribution_shape() -> None:
    assert EllipticalMovePolicy.is_single_token_contribution("Астрахань")
    assert EllipticalMovePolicy.is_single_token_contribution("продолжай")
    assert not EllipticalMovePolicy.is_single_token_contribution("тебе на н")
    assert not EllipticalMovePolicy.is_single_token_contribution("Что такое ООП?")
    assert not EllipticalMovePolicy.is_single_token_contribution("")


def test_canonical_rewrite_keeps_token_and_asks_assistant_move() -> None:
    rewritten = EllipticalMovePolicy.canonical_move_rewrite("Астрахань")
    assert "Астрахань" in rewritten
    assert "своим следующим вкладом" in rewritten
    # Must not invent a letter / "city after token" constraint from the user's move.
    assert "назови город, который следует" not in rewritten
    assert "на букву" not in rewritten.casefold()


def test_needs_canonical_only_for_prior_bound_answer() -> None:
    assert EllipticalMovePolicy.needs_canonical_rewrite(
        user_text="Астрахань",
        continuation_kind="answer",
        refers_to_prior=True,
    )
    assert not EllipticalMovePolicy.needs_canonical_rewrite(
        user_text="Астрахань",
        continuation_kind="new_topic",
        refers_to_prior=False,
    )
    assert not EllipticalMovePolicy.needs_canonical_rewrite(
        user_text="тебе на н",
        continuation_kind="answer",
        refers_to_prior=True,
    )


def test_canonical_rewrite_is_not_an_echo_stimulus() -> None:
    """Writer stimulus must not equal the bare user token."""
    rewritten = EllipticalMovePolicy.canonical_move_rewrite("Астрахань")
    assert not SpokenEchoPolicy.is_bare_echo(user_text="Астрахань", answer=rewritten)
