# tests/unit/test_sed_identity.py

"""SED me → chrome displayName (createFullNameWithInitial SoT)."""

from __future__ import annotations

from palatium_ai.presentation.security.sed_identity import (
    create_full_name_with_initial,
    parse_sed_employee_profile,
    parse_sed_me_identity,
)


def test_create_full_name_with_initial_matches_kancler() -> None:
    assert create_full_name_with_initial("Хомиченок", "Андрей", "Викторович") == "Хомиченок А.В."
    assert create_full_name_with_initial("Иванов", "Иван", None) == "Иванов И."
    assert create_full_name_with_initial(None, None, None) is None


def test_parse_sed_me_identity_extracts_fio() -> None:
    identity = parse_sed_me_identity(
        {
            "id": "emp-1",
            "orgId": 114,
            "lastName": "Хомиченок",
            "firstName": "Андрей",
            "middleName": "Викторович",
        }
    )
    assert identity is not None
    assert identity.user_id == "emp-1"
    assert identity.org_id == "114"
    assert identity.display_name == "Хомиченок А.В."
    assert identity.first_name == "Андрей"


def test_parse_sed_me_identity_rejects_incomplete() -> None:
    assert parse_sed_me_identity({"id": "x"}) is None
    assert parse_sed_me_identity("nope") is None


def test_parse_sed_employee_profile_whitelist() -> None:
    profile = parse_sed_employee_profile(
        {
            "id": "e1",
            "phone": "+375291112233",
            "email": "user@iba.by",
            "extensionNumber": "1234",
            "officeRoom": "401",
            "department": {"id": "d1", "name": "Канцелярия"},
            "post": {"id": "p1", "name": "Специалист"},
            "fullPostName": "Вабищевич Геннадий Викторович",
            "passwordHash": "secret",
        }
    )
    assert profile is not None
    assert profile.phone == "+375291112233"
    assert profile.email == "user@iba.by"
    assert profile.extension_number == "1234"
    assert profile.office_room == "401"
    assert profile.department == "Канцелярия"
    assert profile.post == "Специалист"
    assert profile.full_post_name == "Вабищевич Геннадий Викторович"
