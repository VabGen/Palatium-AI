# tests/unit/test_connectors_router.py

"""`POST /connect`, `GET /callback`, `DELETE /connection` (ADR-0043 S4.1).

Callback приходит **без Bearer** — это браузерная навигация. Значит, проводка держится
на двух вещах, и обе проверяются здесь:

* cookie-отпечаток ``state``: ссылку на вход нельзя переслать другому человеку и получить
  его токены в своём аккаунте;
* машинный статус в query без текста ошибки провайдера и без токенов в URL.

Редирект всегда уводит в UI (или в настроенный ``CONNECTORS_POST_CONNECT_REDIRECT``),
а не отдаёт JSON: этот эндпоинт открывает браузер, а не fetch.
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
    ConnectResult,
    ConnectStart,
    OAuthExchangeFailedError,
    OAuthProviderDeniedError,
    OAuthStateInvalidError,
)
from palatium_ai.core.config.connectors import ConnectorsConfig
from palatium_ai.infrastructure.security.oauth_state_store import state_fingerprint
from palatium_ai.presentation.api.routers import connectors
from palatium_ai.presentation.security.principal import AuthPrincipal

if TYPE_CHECKING:
    import pytest

_STATE = "the-one-time-oauth-state"
_FINGERPRINT = state_fingerprint(_STATE)
_COOKIE = "palatium_oauth_state"


class _StubService:
    """Фейковый ``ConnectorOAuthService``: записывает вызовы и умеет отказывать."""

    def __init__(self, *, begin: Any = None, complete: Any = None, disconnect: Any = None) -> None:
        self.begun: list[dict[str, str]] = []
        self.completed: list[dict[str, str | None]] = []
        self.disconnected: list[dict[str, str]] = []
        self._begin = begin
        self._complete = complete
        self._disconnect = disconnect

    async def begin(self, *, plugin_id: str, user_id: str, org_id: str) -> ConnectStart:
        self.begun.append({"plugin_id": plugin_id, "user_id": user_id, "org_id": org_id})
        if isinstance(self._begin, Exception):
            raise self._begin
        return ConnectStart(authorize_url="https://accounts.example/consent?x=1", state_fingerprint=_FINGERPRINT)

    async def complete(
        self,
        *,
        provider: str,
        state: str,
        code: str | None,
        error: str | None,
    ) -> ConnectResult:
        self.completed.append({"provider": provider, "state": state, "code": code, "error": error})
        if isinstance(self._complete, Exception):
            raise self._complete
        return ConnectResult(plugin_id="gmail", provider=provider, expires_at=None)

    async def disconnect(self, *, plugin_id: str, user_id: str) -> bool:
        self.disconnected.append({"plugin_id": plugin_id, "user_id": user_id})
        if isinstance(self._disconnect, Exception):
            raise self._disconnect
        return True


def _client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    service: _StubService | None = None,
    post_connect_redirect: str | None = None,
) -> TestClient:
    app = FastAPI()
    app.include_router(connectors.router, prefix="/api/connectors")
    app.state.settings = SimpleNamespace(
        connectors=ConnectorsConfig(post_connect_redirect=post_connect_redirect),
    )
    resources = SimpleNamespace(connector_oauth_service=service)
    monkeypatch.setattr(connectors, "get_app_resources", lambda _app: resources)
    monkeypatch.setattr(
        connectors,
        "get_principal",
        lambda _req: AuthPrincipal(subject="user-1", org_id="org-1", roles=frozenset({"user"})),
    )
    return TestClient(app, follow_redirects=False)


# ── POST /{id}/connect ────────────────────────────────────────────────────


def test_connect_returns_the_consent_url_and_binds_state_to_the_browser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _StubService()
    client = _client(monkeypatch, service=service)

    response = client.post("/api/connectors/gmail/connect")

    assert response.status_code == 200
    assert response.json() == {"authorize_url": "https://accounts.example/consent?x=1"}
    assert service.begun == [{"plugin_id": "gmail", "user_id": "user-1", "org_id": "org-1"}]
    cookie = response.headers["set-cookie"]
    assert f"{_COOKIE}={_FINGERPRINT}" in cookie
    assert "HttpOnly" in cookie
    assert "path=/api/connectors" in cookie.lower()
    assert response.headers["cache-control"] == "no-store"
    # Отпечаток, а не сам state: cookie не должна быть вторым носителем одноразового секрета.
    assert _STATE not in response.text
    assert _STATE not in cookie


def test_connect_sets_secure_cookie_behind_https_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, service=_StubService())

    response = client.post("/api/connectors/gmail/connect", headers={"x-forwarded-proto": "https"})

    assert "secure" in response.headers["set-cookie"].lower()


def test_connect_without_the_service_is_service_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, service=None)

    response = client.post("/api/connectors/gmail/connect")

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "connector_not_ready"
    assert "palatium_oauth_state" not in response.headers.get("set-cookie", "")


def test_connect_maps_a_missing_key_to_503(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ключ шифрования — предусловие входа, а не 409 «пользователь сделал не то»."""
    client = _client(monkeypatch, service=_StubService(begin=ConnectorNotReadyError("no key")))

    response = client.post("/api/connectors/gmail/connect")

    assert response.status_code == 503
    assert response.json()["detail"] == {
        "code": "connector_not_ready",
        "message": "Token storage is not configured on this deployment",
    }


def test_connect_maps_an_unknown_connector_to_404(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, service=_StubService(begin=ConnectorNotFoundError("nope")))

    response = client.post("/api/connectors/nope/connect")

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "connector_unknown"


# ── GET /{provider}/callback ──────────────────────────────────────────────


def test_callback_without_the_cookie_is_rejected_before_the_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Без cookie чужой state не должен даже доходить до обмена кода."""
    service = _StubService()
    client = _client(monkeypatch, service=service)

    response = client.get("/api/connectors/google/callback", params={"state": _STATE, "code": "c"})

    assert response.status_code == 302
    assert response.headers["location"] == "/ui/?connector_status=invalid#/plugins"
    assert service.completed == []


def test_callback_with_a_mismatched_cookie_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _StubService()
    client = _client(monkeypatch, service=service)
    client.cookies.set(_COOKIE, state_fingerprint("another-state"), path="/api/connectors")

    response = client.get("/api/connectors/google/callback", params={"state": _STATE, "code": "c"})

    assert response.headers["location"] == "/ui/?connector_status=invalid#/plugins"
    assert service.completed == []


def test_callback_finishes_the_sign_in_and_returns_to_the_connector_card(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _StubService()
    client = _client(monkeypatch, service=service)
    client.cookies.set(_COOKIE, _FINGERPRINT, path="/api/connectors")

    response = client.get("/api/connectors/google/callback", params={"state": _STATE, "code": "code-1"})

    assert response.status_code == 302
    assert response.headers["location"] == "/ui/?connector=gmail&connector_status=connected#/plugins"
    assert service.completed == [
        {"provider": "google", "state": _STATE, "code": "code-1", "error": None},
    ]
    assert response.headers["cache-control"] == "no-store"
    assert f"{_COOKIE}=" in response.headers["set-cookie"]


def test_callback_reports_a_provider_denial_as_a_machine_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _StubService(complete=OAuthProviderDeniedError("user said no"))
    client = _client(monkeypatch, service=service)
    client.cookies.set(_COOKIE, _FINGERPRINT, path="/api/connectors")

    response = client.get(
        "/api/connectors/google/callback",
        params={"state": _STATE, "error": "access_denied"},
    )

    assert response.headers["location"] == "/ui/?connector_status=denied#/plugins"
    # Текст провайдера остаётся в логе: в адресе только машинный статус.
    assert "access_denied" not in response.headers["location"]


def test_callback_maps_an_expired_state_to_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, service=_StubService(complete=OAuthStateInvalidError("gone")))
    client.cookies.set(_COOKIE, _FINGERPRINT, path="/api/connectors")

    response = client.get("/api/connectors/google/callback", params={"state": _STATE, "code": "c"})

    assert response.headers["location"] == "/ui/?connector_status=invalid#/plugins"


def test_callback_maps_a_broken_exchange_to_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, service=_StubService(complete=OAuthExchangeFailedError("boom")))
    client.cookies.set(_COOKIE, _FINGERPRINT, path="/api/connectors")

    response = client.get("/api/connectors/google/callback", params={"state": _STATE, "code": "c"})

    assert response.headers["location"] == "/ui/?connector_status=failed#/plugins"


def test_callback_maps_any_other_oauth_error_to_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, service=_StubService(complete=ConnectorNotConfiguredError("x")))
    client.cookies.set(_COOKIE, _FINGERPRINT, path="/api/connectors")

    response = client.get("/api/connectors/microsoft/callback", params={"state": _STATE, "code": "c"})

    assert response.headers["location"] == "/ui/?connector_status=failed#/plugins"


def test_callback_keeps_the_configured_redirect_and_its_query(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(
        monkeypatch,
        service=_StubService(),
        post_connect_redirect="https://ui.example/app?tab=plugins",
    )
    client.cookies.set(_COOKIE, _FINGERPRINT, path="/api/connectors")

    response = client.get("/api/connectors/google/callback", params={"state": _STATE, "code": "c"})

    assert response.headers["location"] == ("https://ui.example/app?tab=plugins&connector=gmail&connector_status=connected")


def test_callback_passes_a_provider_error_through_to_the_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _StubService()
    client = _client(monkeypatch, service=service)
    client.cookies.set(_COOKIE, _FINGERPRINT, path="/api/connectors")

    client.get(
        "/api/connectors/google/callback",
        params={"state": _STATE, "error": "access_denied"},
    )

    assert service.completed == [
        {"provider": "google", "state": _STATE, "code": None, "error": "access_denied"},
    ]


def test_callback_without_the_service_returns_to_the_ui_with_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Браузер не должен остаться на белом JSON: даже без сервиса уводим в UI."""
    client = _client(monkeypatch, service=None)
    client.cookies.set(_COOKIE, _FINGERPRINT, path="/api/connectors")

    response = client.get("/api/connectors/google/callback", params={"state": _STATE, "code": "c"})

    assert response.status_code == 302
    assert response.headers["location"] == "/ui/?connector_status=failed#/plugins"


def test_callback_drops_the_state_cookie_when_done(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, service=_StubService())
    client.cookies.set(_COOKIE, _FINGERPRINT, path="/api/connectors")

    response = client.get("/api/connectors/google/callback", params={"state": _STATE, "code": "c"})

    set_cookie = response.headers["set-cookie"]
    assert _COOKIE in set_cookie
    assert "expires" in set_cookie.lower()


def test_callback_accepts_the_connector_id_instead_of_the_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`/api/connectors/gmail/callback` — тот же вход: провайдер выводится из каталога.

    Один клиент Google обслуживает три коннектора, поэтому адрес возврата у них общий;
    путь с id коннектора — удобная форма того же callback, identity по-прежнему из state.
    """
    service = _StubService()
    client = _client(monkeypatch, service=service)
    client.cookies.set(_COOKIE, _FINGERPRINT, path="/api/connectors")

    response = client.get("/api/connectors/gmail/callback", params={"state": _STATE, "code": "code-1"})

    assert response.status_code == 302
    assert service.completed == [
        {"provider": "google", "state": _STATE, "code": "code-1", "error": None},
    ]


def test_callback_passes_an_unknown_segment_through_to_the_state_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Неизвестный сегмент не угадывается: его отвергнет проверка state, а не путь."""
    service = _StubService()
    client = _client(monkeypatch, service=service)
    client.cookies.set(_COOKIE, _FINGERPRINT, path="/api/connectors")

    client.get("/api/connectors/nope/callback", params={"state": _STATE, "code": "c"})

    assert service.completed == [{"provider": "nope", "state": _STATE, "code": "c", "error": None}]


# ── DELETE /{id}/connection ───────────────────────────────────────────────


def test_disconnect_reports_false_when_there_was_no_link(monkeypatch: pytest.MonkeyPatch) -> None:
    class _NoLink(_StubService):
        async def disconnect(self, *, plugin_id: str, user_id: str) -> bool:
            self.disconnected.append({"plugin_id": plugin_id, "user_id": user_id})
            return False

    service = _NoLink()
    client = _client(monkeypatch, service=service)

    response = client.delete("/api/connectors/gmail/connection")

    assert response.status_code == 200
    assert response.json() == {"disconnected": False}
    assert service.disconnected == [{"plugin_id": "gmail", "user_id": "user-1"}]


def test_disconnect_maps_an_unknown_connector(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, service=_StubService(disconnect=ConnectorNotFoundError("nope")))

    response = client.delete("/api/connectors/nope/connection")

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "connector_unknown"


def test_disconnect_without_the_service_is_service_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, service=None)

    response = client.delete("/api/connectors/gmail/connection")

    assert response.status_code == 503
