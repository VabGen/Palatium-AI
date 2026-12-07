# tests/unit/test_identity_ask_location.py

"""Location profile slot + identity ask axis (alive-assistant continuity / A+B)."""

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


def test_identity_ask_axis_from_intent_label() -> None:
    """Axis is Intent's closed label — no user-NL regex (055)."""
    assert IdentityAskPolicy.axis("location") == "location"
    assert IdentityAskPolicy.axis("name") == "name"
    assert IdentityAskPolicy.axis("name_and_location") == "name_and_location"
    assert IdentityAskPolicy.axis("none") == "none"
    assert IdentityAskPolicy.coerce_for_task(task_kind="identity_question", identity_ask_axis="location") == "location"
    assert IdentityAskPolicy.coerce_for_task(task_kind="identity_question", identity_ask_axis=None) == "none"
    assert IdentityAskPolicy.coerce_for_task(task_kind="social_conversation", identity_ask_axis="location") == "none"


def test_axis_for_captured_slot() -> None:
    assert IdentityAskPolicy.axis_for_slot("user.location") == "location"
    assert IdentityAskPolicy.axis_for_slot("user.preferred_name") == "name"
    assert IdentityAskPolicy.axis_for_slot("user.org") == "none"


def test_location_ask_does_not_reask_name() -> None:
    reply = render_identity_reply(None, locale="ru-RU", identity_ask_axis="location")
    assert "обращаться" not in reply.casefold()
    assert "жив" in reply.casefold()


def test_unlabeled_identity_does_not_guess_name() -> None:
    """Fail-closed: identity_question without axis must not assert/ask name alone."""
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
    assert "Геннадий" not in reply
    assert "зовут" not in reply.casefold()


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
    reply = render_identity_reply(profile, locale="ru-RU", identity_ask_axis="location")
    assert "Минск" in reply
    assert "обращаться" not in reply.casefold()


def test_compound_ask_states_both_verified_slots() -> None:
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
    assert "Геннадий" in reply
    assert "Минск" in reply
    assert "\n" in reply


def test_compound_ask_missing_location_keeps_name_line() -> None:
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
    reply = render_identity_reply(profile, locale="ru-RU", identity_ask_axis="name_and_location")
    assert "Геннадий" in reply
    assert "жив" in reply.casefold()
