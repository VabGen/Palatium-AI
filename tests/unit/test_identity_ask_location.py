# tests/unit/test_identity_ask_location.py

"""Profile-slot identity axis (alive 2026-12-02): explicit slot card, no canned menu."""

from __future__ import annotations

from datetime import UTC, datetime

from palatium_ai.application.services.identity_reply import render_identity_reply
from palatium_ai.domain.memory.profile_facts import ProfileFact, ProfileProjection, profile_entry_key
from palatium_ai.domain.policies.extract_admission import ExtractAdmissionPolicy
from palatium_ai.domain.policies.identity_ask import IdentityAskPolicy


def test_location_stated_capture() -> None:
    stated = ExtractAdmissionPolicy.stated_profile_fact("я живу в минске")
    assert stated is not None
    assert stated.slot == "user.location"
    assert stated.value.casefold() == "минске"


def test_identity_ask_axis_is_profile_slot() -> None:
    """Axis is Intent's closed ProfileSlot — no user-NL regex (055)."""
    assert IdentityAskPolicy.axis("user.location") == "user.location"
    assert IdentityAskPolicy.axis("user.preferred_name") == "user.preferred_name"
    assert IdentityAskPolicy.axis("name") == "user.preferred_name"  # legacy migrate
    assert IdentityAskPolicy.axis("location") == "user.location"
    assert IdentityAskPolicy.axis("name_and_location") == "none"  # compound → living
    assert IdentityAskPolicy.axis("none") == "none"
    assert (
        IdentityAskPolicy.coerce_for_task(
            task_kind="identity_question",
            identity_ask_axis="user.location",
        )
        == "user.location"
    )
    assert IdentityAskPolicy.coerce_for_task(task_kind="identity_question", identity_ask_axis=None) == "none"
    assert (
        IdentityAskPolicy.coerce_for_task(
            task_kind="social_conversation",
            identity_ask_axis="user.location",
        )
        == "none"
    )


def test_admits_memory_lookup_requires_slot_and_confidence() -> None:
    assert (
        IdentityAskPolicy.admits_memory_lookup(
            task_kind="identity_question",
            identity_ask_axis="user.preferred_name",
            confidence=0.9,
        )
        is True
    )
    assert (
        IdentityAskPolicy.admits_memory_lookup(
            task_kind="identity_question",
            identity_ask_axis="user.preferred_name",
            confidence=0.4,
        )
        is False
    )
    assert (
        IdentityAskPolicy.admits_memory_lookup(
            task_kind="identity_question",
            identity_ask_axis="none",
            confidence=0.99,
        )
        is False
    )


def test_axis_for_captured_slot() -> None:
    assert IdentityAskPolicy.axis_for_slot("user.location") == "user.location"
    assert IdentityAskPolicy.axis_for_slot("user.preferred_name") == "user.preferred_name"
    assert IdentityAskPolicy.axis_for_slot("user.org") == "user.org"
    assert IdentityAskPolicy.axis_for_slot(None) == "none"


def test_location_ask_does_not_reask_name() -> None:
    reply = render_identity_reply(None, locale="ru-RU", identity_ask_axis="user.location")
    assert "обращаться" not in reply.casefold()
    assert "жив" in reply.casefold()


def test_unlabeled_identity_does_not_guess_name() -> None:
    """Fail-closed: identity without a slot must not assert/ask name alone."""
    profile = ProfileProjection(
        user_id="u1",
        facts=(
            ProfileFact(
                entry_key=profile_entry_key("user.preferred_name"),
                slot="user.preferred_name",
                kind="preference",
                text="user.preferred_name: Геннадий",
                value="Геннадий",
                user_id="u1",
                origin="system",
                trust="verified",
                valid_at=datetime(2026, 12, 1, tzinfo=UTC),
            ),
        ),
    )
    reply = render_identity_reply(profile, locale="ru-RU", identity_ask_axis="none")
    assert reply == ""
    assert "Геннадий" not in reply


def test_verified_location_is_stated() -> None:
    profile = ProfileProjection(
        user_id="u1",
        facts=(
            ProfileFact(
                entry_key=profile_entry_key("user.location"),
                slot="user.location",
                kind="preference",
                text="user.location: Минск",
                value="Минск",
                user_id="u1",
                origin="system",
                trust="verified",
                valid_at=datetime(2026, 12, 1, tzinfo=UTC),
            ),
        ),
    )
    reply = render_identity_reply(profile, locale="ru-RU", identity_ask_axis="user.location")
    assert "Минск" in reply
    assert "обращаться" not in reply.casefold()


def test_compound_legacy_axis_is_not_a_multi_slot_card() -> None:
    profile = ProfileProjection(
        user_id="u1",
        facts=(
            ProfileFact(
                entry_key=profile_entry_key("user.preferred_name"),
                slot="user.preferred_name",
                kind="preference",
                text="user.preferred_name: Геннадий",
                value="Геннадий",
                user_id="u1",
                origin="system",
                trust="verified",
                valid_at=datetime(2026, 12, 1, tzinfo=UTC),
            ),
            ProfileFact(
                entry_key=profile_entry_key("user.location"),
                slot="user.location",
                kind="preference",
                text="user.location: Минск",
                value="Минск",
                user_id="u1",
                origin="system",
                trust="verified",
                valid_at=datetime(2026, 12, 1, tzinfo=UTC),
            ),
        ),
    )
    reply = render_identity_reply(profile, locale="ru-RU", identity_ask_axis="name_and_location")
    assert reply == ""
