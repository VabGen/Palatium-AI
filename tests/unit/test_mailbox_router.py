"""`POST /api/connectors/{id}/credentials`: пароль внутрь, ничего наружу (S4.3).

Эндпоинт проверяется на трёх границах:

* успех возвращает только факт связи и подпись аккаунта — поля формы (особенно пароль)
  в ответ не попадают, ``Cache-Control`` запрещает кэш;
* отказ формы и отказ живого входа — разные коды и статусы, и ни один не повторяет
  введённое значение;
* вызывающий определяется принципалом, а не телом запроса: A и B отправляют форму
  «за себя», подменить владельца полем JSON нельзя.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from palatium_ai.application.services.connector_oauth_service import (
    ConnectorNotConfiguredError,
    ConnectorNotFoundError,
    ConnectorNotReadyError,
)
from palatium_ai.application.services.mailbox_credential_service import (
    MailboxConnectResult,
    MailboxCredentialInvalidError,
    MailboxProbeFailedError,
)
from palatium_ai.presentation.api.routers import connectors
from palatium_ai.presentation.security.principal import AuthPrincipal

if TYPE_CHECKING:
    import pytest

_PASSWORD = "app-password-123"
_FORM: dict[str, Any] = {
    "imap_host": "imap.example.com",
    "imap_port": 993,
    "smtp_host": "smtp.example.com",
    "smtp_port": 465,
    "login": "user@example.com",
    "password": _PASSWORD,
}


class _StubMailboxService:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.calls: list[dict[str, object]] = []
        self._error = error

    async def connect(self, **kwargs: object) -> MailboxConnectResult:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        return MailboxConnectResult(plugin_id=str(kwargs["plugin_id"]), account_label=str(kwargs["login"]))


def _client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    service: object | None = None,
    subject: str = "user-a",
) -> TestClient:
    app = FastAPI()
    app.include_router(connectors.router, prefix="/api/connectors")
    app.state.settings = SimpleNamespace(connectors=SimpleNamespace())
    resources = SimpleNamespace(mailbox_credential_service=service)
    monkeypatch.setattr(connectors, "get_app_resources", lambda _app: resources)
    monkeypatch.setattr(
        connectors,
        "get_principal",
        lambda _req: AuthPrincipal(subject=subject, org_id="org-1", roles=frozenset({"user"})),
    )
    return TestClient(app)


def test_a_valid_mailbox_is_saved_and_the_password_is_not_echoed(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _StubMailboxService()
    response = _client(monkeypatch, service=service).post("/api/connectors/email/credentials", json=_FORM)

    assert response.status_code == 200
    assert response.json() == {"connected": True, "account_label": "user@example.com"}
    assert _PASSWORD not in response.text
    assert "password" not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert service.calls[0]["password"] == _PASSWORD
    assert service.calls[0]["user_id"] == "user-a"
    assert service.calls[0]["plugin_id"] == "email"


def test_the_owner_comes_from_the_principal_not_from_the_body(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _StubMailboxService()
    response = _client(monkeypatch, service=service, subject="user-a").post(
        "/api/connectors/email/credentials",
        json=_FORM,
    )

    assert response.status_code == 200
    assert service.calls[0]["user_id"] == "user-a"
    assert service.calls[0]["org_id"] == "org-1"


def test_an_attempt_to_name_the_owner_in_the_body_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _StubMailboxService()
    response = _client(monkeypatch, service=service).post(
        "/api/connectors/email/credentials",
        json={**_FORM, "user_id": "user-b"},
    )

    assert response.status_code == 422
    assert service.calls == []


def test_a_malformed_field_is_422_with_field_and_without_the_value(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _StubMailboxService(error=MailboxCredentialInvalidError(code="mailbox_invalid_host", field="imap_host"))
    response = _client(monkeypatch, service=service).post(
        "/api/connectors/email/credentials",
        json={**_FORM, "imap_host": "imaps://imap.example.com"},
    )

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "mailbox_invalid_host"
    assert detail["field"] == "imap_host"
    assert "imaps://" not in response.text
    assert _PASSWORD not in response.text


def test_a_rejected_login_is_400_without_provider_text(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _StubMailboxService(error=MailboxProbeFailedError("mailbox_auth_rejected"))
    response = _client(monkeypatch, service=service).post("/api/connectors/email/credentials", json=_FORM)

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "mailbox_auth_rejected"
    assert _PASSWORD not in response.text


def test_an_unreachable_server_is_502(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _StubMailboxService(error=MailboxProbeFailedError("mailbox_unreachable"))
    response = _client(monkeypatch, service=service).post("/api/connectors/email/credentials", json=_FORM)

    assert response.status_code == 502


def test_an_oauth_connector_refuses_the_account_form(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _StubMailboxService(error=ConnectorNotConfiguredError("oauth"))
    response = _client(monkeypatch, service=service).post("/api/connectors/gmail/credentials", json=_FORM)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "connector_not_configured"


def test_an_unknown_connector_is_404(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _StubMailboxService(error=ConnectorNotFoundError("nope"))
    response = _client(monkeypatch, service=service).post("/api/connectors/nope/credentials", json=_FORM)

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "connector_unknown"


def test_without_a_secret_key_the_form_is_503(monkeypatch: pytest.MonkeyPatch) -> None:
    response = _client(monkeypatch, service=None).post("/api/connectors/email/credentials", json=_FORM)

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "connector_not_ready"


def test_the_encryption_key_absence_is_not_mistaken_for_a_client_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _StubMailboxService(error=ConnectorNotReadyError("no key"))
    response = _client(monkeypatch, service=service).post("/api/connectors/email/credentials", json=_FORM)

    assert response.status_code == 503
