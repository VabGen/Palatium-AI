"""SPEC-005 contract: the profile projection obeys ADR 0008 and never guesses a slot.

I8 says a question about the user is answered from the facts store. That is only true if
the read model cannot be filled by (a) a document's content, (b) another user's row,
(c) a mis-stamped ``trust=verified`` on an extract row, or (d) a guess about which fact
is the user's name. Each of those is one defect from the production log, pinned here.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from palatium_ai.domain.memory.profile_facts import (
    PROFILE_SLOT_KEY,
    ProfileFact,
    ProfileProjection,
    coerce_profile_slot,
    project_profile,
)

_USER = "user-1"


def _entry(**overrides: Any) -> dict[str, object]:
    """A stored medium row as ``MemoryPort.list_entries`` returns it."""
    row: dict[str, object] = {
        "_entry_key": "add-addressing",
        "text": "Обращаться: Геннадий",
        "kind": "preference",
        "value": "Геннадий",
        PROFILE_SLOT_KEY: "user.preferred_name",
        "user_id": _USER,
        "confidence": 1.0,
        "origin": "user_hitl",
        "trust": "verified",
    }
    row.update(overrides)
    return row


def _fact(**overrides: Any) -> ProfileFact:
    payload: dict[str, Any] = {
        "entry_key": "add-x",
        "slot": "user.preferred_name",
        "kind": "preference",
        "text": "Обращаться: Геннадий",
        "value": "Геннадий",
        "user_id": _USER,
        "origin": "user_hitl",
        "trust": "verified",
        "confidence": 1.0,
    }
    payload.update(overrides)
    return ProfileFact(**payload)


def test_a_verified_fact_becomes_a_usable_name() -> None:
    projection = project_profile([_entry()], user_id=_USER)

    assert projection.usable_name == "Геннадий"
    assert projection.unverified_name is None
    assert projection.skipped == 0


def test_verified_wins_over_inferred_for_the_same_slot() -> None:
    rows = [
        _entry(_entry_key="add-old", value="Gennady", origin="extract", trust="inferred"),
        _entry(_entry_key="add-new", value="Геннадий"),
    ]

    projection = project_profile(rows, user_id=_USER)

    assert projection.usable_name == "Геннадий"


def test_an_extract_row_cannot_claim_verified_trust() -> None:
    """ADR 0008 §2: sleep-time extract is inferred-only; a bad stamp is demoted, not trusted."""
    projection = project_profile([_entry(origin="extract", trust="verified")], user_id=_USER)

    assert projection.facts[0].trust == "inferred"
    assert projection.usable_name is None, "a demoted name must not be stated as fact"


def test_the_model_itself_refuses_a_ceiling_violation() -> None:
    with pytest.raises(ValueError, match="ADR 0008"):
        _fact(origin="extract", trust="verified")


def test_quarantined_rows_never_enter_the_profile() -> None:
    projection = project_profile([_entry(trust="quarantined")], user_id=_USER)

    assert projection.facts == ()
    assert projection.skipped == 1


def test_another_users_row_is_dropped_and_counted() -> None:
    projection = project_profile([_entry(user_id="someone-else")], user_id=_USER)

    assert projection.facts == ()
    assert projection.skipped == 1


def test_a_slot_is_never_inferred_from_text() -> None:
    """«В договоре указан Иванов И.И.» — content of a file, not the user's name."""
    doc_row = {
        "_entry_key": "add-8f21",
        "text": "Иванов И.И. указан в договоре как директор",
        "kind": "fact",
        "user_id": _USER,
        "origin": "extract",
        "trust": "inferred",
    }

    projection = project_profile([doc_row], user_id=_USER)

    assert projection.facts[0].slot is None
    assert projection.name_fact is None
    assert projection.usable_name is None


def test_an_unknown_slot_value_is_not_a_slot() -> None:
    assert coerce_profile_slot("user.preferred_name") == "user.preferred_name"
    assert coerce_profile_slot("user.salary") is None
    assert coerce_profile_slot(None) is None
    assert coerce_profile_slot(42) is None


def test_a_slot_without_an_explicit_value_cannot_be_asserted() -> None:
    """Text alone is not a value: «User prefers to be addressed as Alex» stays unparsed."""
    projection = project_profile([_entry(value="")], user_id=_USER)

    assert projection.name_fact is not None
    assert projection.usable_name is None


def test_an_inferred_name_is_offered_only_for_confirmation() -> None:
    projection = project_profile([_entry(origin="extract", trust="inferred")], user_id=_USER)

    assert projection.usable_name is None
    assert projection.unverified_name == "Геннадий"


def test_the_newest_verified_fact_wins_when_both_are_verified() -> None:
    now = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
    rows = [
        _entry(_entry_key="add-old", value="Геннадий", valid_at=(now - timedelta(days=30)).isoformat()),
        _entry(_entry_key="add-new", value="Геннадий Петров", valid_at=now.isoformat()),
    ]

    assert project_profile(rows, user_id=_USER).usable_name == "Геннадий Петров"


def test_the_answer_does_not_depend_on_storage_row_order() -> None:
    now = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
    rows = [
        _entry(_entry_key="add-a", value="Альфа", valid_at=now.isoformat()),
        _entry(_entry_key="add-b", value="Бета", valid_at=now.isoformat()),
    ]

    forward = project_profile(rows, user_id=_USER).usable_name
    backward = project_profile(list(reversed(rows)), user_id=_USER).usable_name

    assert forward == backward


def test_a_value_carrying_a_service_marker_is_not_renderable() -> None:
    projection = project_profile([_entry(value="<<<UNTRUSTED_TOOL_OUTPUT gennady>>>")], user_id=_USER)

    assert projection.usable_name is None


def test_an_empty_user_id_is_a_caller_bug_not_an_empty_profile() -> None:
    with pytest.raises(ValueError, match="user_id"):
        project_profile([], user_id="   ")


def test_the_projection_is_immutable() -> None:
    projection = ProfileProjection(user_id=_USER)

    with pytest.raises(ValueError):
        projection.user_id = "other"  # type: ignore[misc]
