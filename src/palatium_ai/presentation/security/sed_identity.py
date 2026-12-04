# src/palatium_ai/presentation/security/sed_identity.py

"""Parse display identity from raw Канцлер ``/api/employee/me`` JSON.

SoT name short form: JavaEdms ``frontend/src/scripts/fullName.js``
``createFullNameWithInitial`` → ``LastName F.M.`` (e.g. ``Хомиченок А.В.``).
JWT claims stay minimal (``sub``/``org_id``); display fields ride the exchange body only.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SedMeIdentity:
    """Actor ids + chrome display fields from live ``employee/me``."""

    user_id: str
    org_id: str
    first_name: str | None
    last_name: str | None
    middle_name: str | None
    display_name: str | None


@dataclass(frozen=True, slots=True)
class SedEmployeeProfile:
    """Whitelist from ``GET api/employee/{id}`` (EmployeeDto) for Settings + self card.

    Phone/email are the actor's own SED directory fields — not Palatium IdP binds.
    """

    phone: str | None = None
    email: str | None = None
    extension_number: str | None = None
    office_room: str | None = None
    department: str | None = None
    post: str | None = None
    full_post_name: str | None = None


def _optional_name(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _nested_name(raw: object) -> str | None:
    if isinstance(raw, dict):
        return _optional_name(raw.get("name") or raw.get("postName") or raw.get("title"))
    if isinstance(raw, str):
        return _optional_name(raw)
    return None


def normalize_sed_id(value: object) -> str | None:
    """Accept non-empty ``str`` or non-bool ``int`` SED ids; reject the rest."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    return None


def create_full_name_with_initial(
    last_name: str | None,
    first_name: str | None,
    middle_name: str | None,
) -> str | None:
    """Mirror Канцлер ``createFullNameWithInitial`` (read-only SoT, not invented)."""
    last = (last_name or "").strip()
    first = (first_name or "").strip()
    middle = (middle_name or "").strip()
    initial_first = f"{first[0].upper()}." if first else ""
    initial_middle = f"{middle[0].upper()}." if middle else ""
    display = f"{last} {initial_first}{initial_middle}".strip()
    return display or None


def parse_sed_me_identity(payload: object) -> SedMeIdentity | None:
    """Return identity when ``id``+``orgId`` present; ``None`` if body unusable."""
    if not isinstance(payload, dict):
        return None
    user_id = normalize_sed_id(payload.get("id"))
    org_id = normalize_sed_id(payload.get("orgId"))
    if user_id is None or org_id is None:
        return None
    first = _optional_name(payload.get("firstName"))
    last = _optional_name(payload.get("lastName"))
    middle = _optional_name(payload.get("middleName"))
    display = create_full_name_with_initial(last, first, middle)
    return SedMeIdentity(
        user_id=user_id,
        org_id=org_id,
        first_name=first,
        last_name=last,
        middle_name=middle,
        display_name=display,
    )


def parse_sed_employee_profile(payload: object) -> SedEmployeeProfile | None:
    """Parse EmployeeDto contact/org whitelist; ``None`` if body is not an object."""
    if not isinstance(payload, dict):
        return None
    return SedEmployeeProfile(
        phone=_optional_name(payload.get("phone")),
        email=_optional_name(payload.get("email") or payload.get("mail")),
        extension_number=_optional_name(payload.get("extensionNumber")),
        office_room=_optional_name(payload.get("officeRoom")),
        department=_nested_name(payload.get("department"))
        or _optional_name(payload.get("departmentName")),
        post=_nested_name(payload.get("post")),
        full_post_name=_optional_name(payload.get("fullPostName")),
    )
