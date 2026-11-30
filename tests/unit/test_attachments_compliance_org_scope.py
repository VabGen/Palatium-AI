"""Compliance export is a tenant boundary, not only a role check (repro / regression).

``GET /api/attachments/compliance-export`` listed attachment metadata for *any*
thread id once the caller carried the manager role: the route checked the role and
then fetched the owner from the session, but never compared the session's tenant
with the principal's. A manager of org-A could export org-B's filenames, sizes and
PII flags by guessing a thread id.

Written red first (manager org-A + thread org-B → 200 with records), then the gate
compares the thread's tenant with the principal's. The thread's tenant is the
server-written ``session.context["org_id"]`` (``intent_service`` stamps it from the
JWT; ``SERVER_CONTROL_CONTEXT_KEYS`` keeps clients from writing it), and an unknown
tenant is **denied** — a missing org cannot prove that the export is in scope.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from palatium_ai.application.services.attachment_service import AttachmentComplianceRecord
from palatium_ai.core.config.security import SecurityConfig
from palatium_ai.domain.sessions.models import SessionRecord
from palatium_ai.presentation.api.routers import attachments
from palatium_ai.presentation.security.principal import AuthPrincipal

if TYPE_CHECKING:
    import pytest

THREAD_ID = "thread-tenant-b"
_OWNER = "user-b"
_ORG_A = "org-a"
_ORG_B = "org-b"


def _session(*, org_id: str | None) -> SessionRecord:
    now = datetime.now(UTC)
    context: dict[str, object] = {} if org_id is None else {"org_id": org_id}
    return SessionRecord(
        id=uuid4(),
        thread_id=THREAD_ID,
        user_id=_OWNER,
        status="active",
        context=context,
        created_at=now,
        updated_at=now,
    )


def _record() -> AttachmentComplianceRecord:
    return AttachmentComplianceRecord(
        id=uuid4(),
        filename="salary-review-org-b.pdf",
        mime_type="application/pdf",
        status="ready",
        rejection_reason=None,
        created_at=datetime.now(UTC),
        expires_at=None,
        page_count=3,
        size_bytes=4096,
        contains_pii=True,
    )


def _client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    caller_org: str,
    roles: frozenset[str],
    thread_org: str | None,
) -> TestClient:
    service = SimpleNamespace(compliance_export_for_thread=AsyncMock(return_value=(_record(),)))
    session_service = SimpleNamespace(get_session=AsyncMock(return_value=_session(org_id=thread_org)))
    resources = SimpleNamespace(session_service=session_service, attachment_service=service)
    monkeypatch.setattr(attachments, "get_app_resources", lambda _app: resources)
    monkeypatch.setattr(
        attachments,
        "get_principal",
        lambda _req: AuthPrincipal(subject="manager-a", org_id=caller_org, roles=roles),
    )

    app = FastAPI()
    app.state.security_config = SecurityConfig(manager_roles="manager,admin", admin_roles="admin")
    app.include_router(attachments.router, prefix="/attachments")
    client = TestClient(app)
    client.service = service  # type: ignore[attr-defined]
    return client


def test_manager_of_other_org_is_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    """The defect: a cross-tenant manager previously got the full metadata list."""
    client = _client(
        monkeypatch,
        caller_org=_ORG_A,
        roles=frozenset({"manager"}),
        thread_org=_ORG_B,
    )

    response = client.get("/attachments/compliance-export", params={"thread_id": THREAD_ID})

    assert response.status_code == 403, response.text
    client.service.compliance_export_for_thread.assert_not_awaited()  # type: ignore[attr-defined]


def test_manager_of_same_org_gets_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    """Control: the gate is about tenancy, not about disabling the feature."""
    client = _client(
        monkeypatch,
        caller_org=_ORG_A,
        roles=frozenset({"manager"}),
        thread_org=_ORG_A,
    )

    response = client.get("/attachments/compliance-export", params={"thread_id": THREAD_ID})

    assert response.status_code == 200, response.text
    assert response.json()["items"][0]["filename"] == "salary-review-org-b.pdf"


def test_thread_without_tenant_is_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail closed: a thread whose org was never stamped is not exportable."""
    client = _client(
        monkeypatch,
        caller_org=_ORG_A,
        roles=frozenset({"manager"}),
        thread_org=None,
    )

    response = client.get("/attachments/compliance-export", params={"thread_id": THREAD_ID})

    assert response.status_code == 403, response.text


def test_manager_without_org_claim_is_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    """A manager JWT without ``org_id`` cannot prove scope — refuse, do not guess."""
    client = _client(
        monkeypatch,
        caller_org="",
        roles=frozenset({"manager"}),
        thread_org=_ORG_A,
    )

    response = client.get("/attachments/compliance-export", params={"thread_id": THREAD_ID})

    assert response.status_code == 403, response.text


def test_admin_may_cross_tenants(monkeypatch: pytest.MonkeyPatch) -> None:
    """Admin is the documented break-glass role for every tenant."""
    client = _client(
        monkeypatch,
        caller_org=_ORG_A,
        roles=frozenset({"admin"}),
        thread_org=_ORG_B,
    )

    response = client.get("/attachments/compliance-export", params={"thread_id": THREAD_ID})

    assert response.status_code == 200, response.text


def test_non_manager_is_still_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unchanged contract: the role gate alone already refused a plain user."""
    client = _client(
        monkeypatch,
        caller_org=_ORG_A,
        roles=frozenset({"user"}),
        thread_org=_ORG_A,
    )

    response = client.get("/attachments/compliance-export", params={"thread_id": THREAD_ID})

    assert response.status_code == 403, response.text
