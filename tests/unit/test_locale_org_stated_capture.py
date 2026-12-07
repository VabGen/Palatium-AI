# tests/unit/test_locale_org_stated_capture.py

"""Sync value capture for locale/org slots (D4 — no wait for extract)."""

from __future__ import annotations

from palatium_ai.domain.policies.extract_admission import ExtractAdmissionPolicy


def test_locale_stated_maps_to_bcp47() -> None:
    stated = ExtractAdmissionPolicy.stated_profile_fact("пиши по-русски")
    assert stated is not None
    assert stated.slot == "user.locale"
    assert stated.value == "ru-RU"


def test_org_stated_captures_name() -> None:
    stated = ExtractAdmissionPolicy.stated_profile_fact("я работаю в Ромашка")
    assert stated is not None
    assert stated.slot == "user.org"
    assert stated.value == "Ромашка"
