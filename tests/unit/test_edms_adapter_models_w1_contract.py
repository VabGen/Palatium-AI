"""W1 wire-subset contract: synthetic fixtures parse; extras ignored; unknown status ok."""

from __future__ import annotations

import json

from pathlib import Path

import pytest

from pydantic import ValidationError

from mcp_servers.edms.edms_adapter.models import (
    DOCUMENT_STATUS_KNOWN,
    W1_PERMISSIONS,
    CurrentUser,
    DocumentArchiveRequest,
    DocumentCard,
    DocumentHit,
    EmployeeHit,
    SearchEnvelope,
    SliceDto,
)

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "edms"


def _load(name: str) -> dict[str, object]:
    raw = json.loads((_FIXTURES / name).read_text(encoding="utf-8"))
    synthetic = raw.get("_synthetic") is True
    recorded = raw.get("_source") == "recorded" and raw.get("_sanitized") is True
    assert synthetic ^ recorded, f"{name}: need synthetic XOR recorded+sanitized"
    return raw


def test_employee_me_fixture_parses_current_user() -> None:
    data = _load("employee_me.json")
    user = CurrentUser.model_validate(data)
    assert str(user.id) == "11111111-1111-1111-1111-111111111111"
    assert user.last_name == "Иванов"
    assert user.department_name == "Канцелярия"
    assert user.authorities is not None
    assert len(user.authorities) == 3
    # extras ignored
    assert not hasattr(user, "widgets") or "widgets" not in user.model_fields_set


def test_document_get_fixture_parses_card_and_ignores_history() -> None:
    data = _load("document_get.json")
    card = DocumentCard.model_validate(data)
    assert str(card.id).startswith("aaaaaaaa")
    assert card.reg_number == "12/34"
    assert card.short_summary == "Договор поставки"
    assert card.doc_category_constant == "CONTRACT"
    assert card.status == "REGISTERED"
    assert card.organization_id == "org-1"
    dumped = card.model_dump()
    assert "summary" not in dumped
    assert "processHistory" not in dumped


def test_full_search_slice_and_unknown_status() -> None:
    data = _load("full_search.json")
    page = SliceDto[DocumentHit].model_validate(data)
    assert page.number_of_elements == 1
    assert page.has_next is False
    hit = page.content[0]
    assert hit.short_summary == "Акт сверки"
    assert hit.status == "UNKNOWN_CUSTOM_STATUS"
    assert hit.status not in DOCUMENT_STATUS_KNOWN
    # score must not appear on wire model
    assert "score" not in DocumentHit.model_fields


def test_document_list_short_parses() -> None:
    data = _load("document_list.json")
    page = SliceDto[DocumentHit].model_validate(data)
    assert len(page.content) == 1
    assert page.content[0].reg_number == "5/A"
    assert page.content[0].doc_category_constant == "OUTGOING"


def test_employee_search_slice_parses_department() -> None:
    data = _load("employee_search.json")
    page = SliceDto[EmployeeHit].model_validate(data)
    emp = page.content[0]
    assert emp.last_name == "Петров"
    assert emp.department is not None
    assert emp.department.name == "Отдел кадров"


def test_optional_fields_may_be_absent() -> None:
    card = DocumentCard.model_validate({"id": "00000000-0000-0000-0000-000000000001"})
    assert card.reg_number is None
    assert card.status is None
    user = CurrentUser.model_validate({"id": "00000000-0000-0000-0000-000000000002"})
    assert user.department_name is None
    assert user.authorities is None


def test_archive_request_requires_in_archive() -> None:
    req = DocumentArchiveRequest.model_validate({"inArchive": True})
    assert req.in_archive is True
    with pytest.raises(ValidationError):
        DocumentArchiveRequest.model_validate({})


def test_search_envelope_host_shape() -> None:
    env = SearchEnvelope.model_validate(
        {
            "hits": [{"id": "00000000-0000-0000-0000-000000000003", "regNumber": "1"}],
            "total": 1,
            "returned": 1,
            "truncated": False,
        }
    )
    assert env.returned == 1
    assert env.hits[0].reg_number == "1"


def test_w1_permissions_closed_set() -> None:
    assert "READ_EMPLOYEE" in W1_PERMISSIONS
    assert "UPDATE_DOCUMENT_IN_ARCHIVE_VIEW" in W1_PERMISSIONS
    assert "READ_ALL_ORGANIZATION_DOCUMENT" in W1_PERMISSIONS
    assert len(W1_PERMISSIONS) == 3
