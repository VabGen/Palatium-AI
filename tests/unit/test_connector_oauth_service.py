# tests/unit/test_connector_oauth_service.py

"""``begin`` → провайдер → ``complete`` (ADR-0043 S4.1).

Проверяется порядок и fail-closed-свойства, а не «сервис умеет ходить в Google»:

* без ``CONNECTORS_SECRET_KEY`` вход не начинается вовсе — незашифрованный токен в базе
  хуже честного «вход не настроен»;
* ``state`` одноразовый: повторный callback не находит записи и не переписывает связь;
* отказ провайдера не превращается в пустую связь;
* секрет пишется **до** строки связи, а сбой записи связи удаляет секрет — витрина не
  должна увидеть ``connected`` без токенов.

Сеть подменена ``httpx.MockTransport``: ни одного живого запроса, тело обмена проверяется
как контракт (PKCE-verifier из ``begin``, а не выдуманный заново).
"""

from __future__ import annotations

import json

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs

import httpx
import pytest

from sqlalchemy.exc import OperationalError

from palatium_ai.application.services.connector_oauth_service import (
    ConnectorExpiredError,
    ConnectorNotConfiguredError,
    ConnectorNotConnectedError,
    ConnectorNotFoundError,
    ConnectorNotReadyError,
    ConnectorOAuthService,
    OAuthExchangeFailedError,
    OAuthProviderDeniedError,
    OAuthStateInvalidError,
    build_connector_oauth_service,
)
from palatium_ai.core.config.connectors import ConnectorsConfig
from palatium_ai.core.security.connector_secret_box import ConnectorSecretBox, secret_aad
from palatium_ai.domain.integrations.connection import PluginConnection

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

_KEY = "test-connectors-key-material-0123456789"
_GOOGLE_REDIRECT = "https://app.example/api/connectors/google/callback"
_MS_REDIRECT = "https://app.example/api/connectors/microsoft/callback"
_NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


class _States:
    """Фейковый ``OAuthStateStorePort``: одноразовое хранилище в памяти."""

    def __init__(self) -> None:
        self.saved: dict[str, dict[str, str]] = {}

    async def put(self, *, state: str, payload: Mapping[str, str]) -> None:
        self.saved[state] = dict(payload)

    async def take(self, *, state: str) -> dict[str, str] | None:
        return self.saved.pop(state, None)


class _Secrets:
    """Фейковый ``ConnectorSecretStorePort``: помнит шифротексты и удаления."""

    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}
        self.deleted: list[tuple[str, str]] = []

    async def put_secret(self, *, user_id: str, secret_ref: str, sealed: str) -> None:
        self.values[(user_id, secret_ref)] = sealed

    async def get_secret(self, *, user_id: str, secret_ref: str) -> str | None:
        return self.values.get((user_id, secret_ref))

    async def delete_secret(self, *, user_id: str, secret_ref: str) -> bool:
        self.deleted.append((user_id, secret_ref))
        return self.values.pop((user_id, secret_ref), None) is not None


class _Connections:
    """Фейковый ``PluginConnectionStorePort``; ``fail`` имитирует падение БД."""

    def __init__(self, *, fail: bool = False) -> None:
        self.records: dict[tuple[str, str], PluginConnection] = {}
        self.fail = fail
        self.events: list[str] = []

    async def list_connections(self, *, user_id: str) -> tuple[PluginConnection, ...]:
        return tuple(record for (uid, _), record in self.records.items() if uid == user_id)

    async def upsert_connection(self, *, user_id: str, org_id: str, connection: PluginConnection) -> None:
        self.events.append("connection")
        if self.fail:
            raise OperationalError("upsert", {}, Exception("db down"))
        self.records[(user_id, connection.plugin_id)] = connection

    async def delete_connection(self, *, user_id: str, plugin_id: str) -> bool:
        return self.records.pop((user_id, plugin_id), None) is not None

    async def mark_expired(self, *, user_id: str, plugin_id: str, reason: str) -> bool:
        existing = self.records.get((user_id, plugin_id))
        if existing is None:
            return False
        self.records[(user_id, plugin_id)] = PluginConnection(
            plugin_id=existing.plugin_id,
            status="expired",
            last_error=reason,
        )
        return True


def _settings(**overrides: Any) -> ConnectorsConfig:
    values: dict[str, Any] = {
        "google_client_id": "google-client-id",
        "google_client_secret": "google-client-secret",
        "google_redirect_uri": _GOOGLE_REDIRECT,
        "ms_graph_tenant_id": "tenant-42",
        "ms_graph_client_id": "ms-client-id",
        "ms_graph_client_secret": "ms-client-secret",
        "ms_graph_redirect_uri": _MS_REDIRECT,
        "secret_key": _KEY,
    }
    values.update(overrides)
    # ``_env_file=None``: тест не должен зависеть от локального ``env/.env``.
    return ConnectorsConfig(_env_file=None, **values)  # type: ignore[call-arg]


def _ok_handler(
    payload: dict[str, Any] | None = None,
    *,
    status_code: int = 200,
) -> Callable[[httpx.Request], httpx.Response]:
    body = payload or {
        "access_token": "ya29.access",
        "token_type": "Bearer",
        "refresh_token": "1//refresh",
        "scope": "https://www.googleapis.com/auth/gmail.modify",
        "expires_in": 3599,
        "refresh_token_expires_in": 604800,
    }
    return lambda _request: httpx.Response(status_code, json=body)


def _service(
    *,
    settings: ConnectorsConfig | None = None,
    states: _States | None = None,
    secrets: _Secrets | None = None,
    connections: _Connections | None = None,
    handler: Callable[[httpx.Request], httpx.Response] | None = None,
    box: ConnectorSecretBox | str | None = "default",
) -> tuple[ConnectorOAuthService, _States, _Secrets, _Connections]:
    states = states or _States()
    secrets = secrets or _Secrets()
    connections = connections or _Connections()
    resolved_settings = settings or _settings()
    if box == "default":
        key = resolved_settings.secret_key_value()
        resolved_box = None if key is None else ConnectorSecretBox(key)
    else:
        resolved_box = box
    transport = httpx.MockTransport(handler or _ok_handler())
    service = ConnectorOAuthService(
        settings=resolved_settings,
        connections=connections,
        secrets=secrets,
        states=states,
        box=resolved_box,
        now=lambda: _NOW,
        http_client_factory=lambda: httpx.AsyncClient(transport=transport),
    )
    return service, states, secrets, connections


# ── begin ─────────────────────────────────────────────────────────────────


@pytest.mark.asyncio()
async def test_begin_returns_a_consent_url_and_stores_one_time_state() -> None:
    service, states, _secrets, connections = _service()

    started = await service.begin(plugin_id="gmail", user_id="user-1", org_id="org-1")

    assert started.authorize_url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert "code_challenge_method=S256" in started.authorize_url
    assert "access_type=offline" in started.authorize_url
    ((_state, payload),) = states.saved.items()
    assert payload["user_id"] == "user-1"
    assert payload["org_id"] == "org-1"
    assert payload["plugin_id"] == "gmail"
    assert payload["provider"] == "google"
    assert payload["verifier"]
    assert payload["redirect_uri"] == _GOOGLE_REDIRECT
    assert connections.events == [], "begin must not touch the database"


@pytest.mark.asyncio()
async def test_begin_for_microsoft_uses_its_own_redirect_uri() -> None:
    service, states, _secrets, _connections = _service()

    started = await service.begin(plugin_id="outlook", user_id="user-1", org_id="")

    assert "login.microsoftonline.com/tenant-42" in started.authorize_url
    assert "offline_access" in started.authorize_url
    ((_state, payload),) = states.saved.items()
    assert payload["provider"] == "microsoft"
    assert payload["redirect_uri"] == _MS_REDIRECT
    assert payload["org_id"] == "user-1", "пустой org_id не должен давать пустой скоуп"


@pytest.mark.asyncio()
async def test_begin_without_encryption_key_is_closed() -> None:
    """Незашифрованный токен в базе хуже, чем отказ начать вход."""
    service, states, _secrets, _connections = _service(settings=_settings(secret_key=None))

    with pytest.raises(ConnectorNotReadyError):
        await service.begin(plugin_id="gmail", user_id="user-1", org_id="org-1")
    assert states.saved == {}


@pytest.mark.asyncio()
async def test_begin_without_the_client_is_not_configured() -> None:
    service, _states, _secrets, _connections = _service(settings=_settings(google_client_id=None, google_client_secret=None))

    with pytest.raises(ConnectorNotConfiguredError):
        await service.begin(plugin_id="gmail", user_id="user-1", org_id="org-1")


@pytest.mark.asyncio()
async def test_begin_refuses_a_mailbox_connector() -> None:
    """Ящик настраивается формой (S6), а не редиректом к провайдеру."""
    service, _states, _secrets, _connections = _service()

    with pytest.raises(ConnectorNotConfiguredError):
        await service.begin(plugin_id="email", user_id="user-1", org_id="org-1")


@pytest.mark.asyncio()
async def test_begin_refuses_a_document_tool_and_an_unknown_id() -> None:
    service, _states, _secrets, _connections = _service()

    with pytest.raises(ConnectorNotConfiguredError):
        await service.begin(plugin_id="pdf", user_id="user-1", org_id="org-1")
    with pytest.raises(ConnectorNotFoundError):
        await service.begin(plugin_id="nope", user_id="user-1", org_id="org-1")


@pytest.mark.asyncio()
async def test_begin_requires_a_caller_identity() -> None:
    service, _states, _secrets, _connections = _service()

    with pytest.raises(ValueError):
        await service.begin(plugin_id="gmail", user_id="  ", org_id="org-1")


# ── complete ──────────────────────────────────────────────────────────────


@pytest.mark.asyncio()
async def test_complete_exchanges_the_code_and_seals_the_tokens() -> None:
    seen: list[dict[str, list[str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(parse_qs(request.content.decode()))
        return _ok_handler()(request)

    service, states, secrets, connections = _service(handler=handler)
    await service.begin(plugin_id="gmail", user_id="user-1", org_id="org-1")
    state = next(iter(states.saved))
    verifier = states.saved[state]["verifier"]

    result = await service.complete(provider="google", state=state, code="auth-code", error=None)

    assert result.plugin_id == "gmail"
    assert result.provider == "google"
    assert result.expires_at == _NOW + timedelta(days=7)
    form = seen[0]
    assert form["grant_type"] == ["authorization_code"]
    assert form["code"] == ["auth-code"]
    assert form["code_verifier"] == [verifier], "the verifier must come from begin"

    sealed = secrets.values[("user-1", "connector:gmail")]
    opened = ConnectorSecretBox(_KEY).open(sealed, aad=secret_aad(user_id="user-1", plugin_id="gmail"))
    assert b"ya29.access" in opened
    assert b"1//refresh" in opened
    assert "ya29.access" not in sealed

    record = connections.records[("user-1", "gmail")]
    assert record.status == "connected"
    assert record.secret_ref == "connector:gmail"
    assert record.connected_at == _NOW
    assert record.expires_at == _NOW + timedelta(days=7)


@pytest.mark.asyncio()
async def test_complete_writes_the_secret_before_the_connection_row() -> None:
    order: list[str] = []

    class OrderedSecrets(_Secrets):
        async def put_secret(self, *, user_id: str, secret_ref: str, sealed: str) -> None:
            order.append("secret")
            await super().put_secret(user_id=user_id, secret_ref=secret_ref, sealed=sealed)

    class OrderedConnections(_Connections):
        async def upsert_connection(self, *, user_id: str, org_id: str, connection: PluginConnection) -> None:
            order.append("connection")
            await super().upsert_connection(user_id=user_id, org_id=org_id, connection=connection)

    service, states, _secrets, _connections = _service(
        secrets=OrderedSecrets(),
        connections=OrderedConnections(),
    )
    await service.begin(plugin_id="gmail", user_id="user-1", org_id="org-1")
    state = next(iter(states.saved))

    await service.complete(provider="google", state=state, code="auth-code", error=None)

    assert order == ["secret", "connection"]


@pytest.mark.asyncio()
async def test_complete_is_single_use() -> None:
    """Повторно предъявленный callback не должен перезаписать связь вторым обменом."""
    service, states, _secrets, _connections = _service()
    await service.begin(plugin_id="gmail", user_id="user-1", org_id="org-1")
    state = next(iter(states.saved))

    await service.complete(provider="google", state=state, code="auth-code", error=None)
    with pytest.raises(OAuthStateInvalidError):
        await service.complete(provider="google", state=state, code="auth-code", error=None)


@pytest.mark.asyncio()
async def test_complete_of_an_unknown_state_does_not_call_the_provider() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append("http")
        return _ok_handler()(request)

    service, _states, _secrets, _connections = _service(handler=handler)

    with pytest.raises(OAuthStateInvalidError):
        await service.complete(provider="google", state="never-issued", code="code", error=None)
    assert calls == []


@pytest.mark.asyncio()
async def test_provider_denial_does_not_create_a_connection() -> None:
    service, states, secrets, connections = _service()
    await service.begin(plugin_id="gmail", user_id="user-1", org_id="org-1")
    state = next(iter(states.saved))

    with pytest.raises(OAuthProviderDeniedError):
        await service.complete(provider="google", state=state, code=None, error="access_denied")
    assert secrets.values == {}
    assert connections.records == {}


@pytest.mark.asyncio()
async def test_callback_with_neither_code_nor_error_is_invalid() -> None:
    service, states, _secrets, _connections = _service()
    await service.begin(plugin_id="gmail", user_id="user-1", org_id="org-1")
    state = next(iter(states.saved))

    with pytest.raises(OAuthStateInvalidError):
        await service.complete(provider="google", state=state, code="  ", error=None)


@pytest.mark.asyncio()
async def test_state_issued_for_google_is_not_accepted_at_the_microsoft_callback() -> None:
    service, states, _secrets, _connections = _service()
    await service.begin(plugin_id="gmail", user_id="user-1", org_id="org-1")
    state = next(iter(states.saved))

    with pytest.raises(OAuthStateInvalidError):
        await service.complete(provider="microsoft", state=state, code="code", error=None)


@pytest.mark.asyncio()
async def test_a_redirect_uri_changed_mid_flight_is_refused() -> None:
    """Код выписан на старый адрес: обмен всё равно откажет, честнее не пробовать."""
    service, states, _secrets, _connections = _service()
    await service.begin(plugin_id="gmail", user_id="user-1", org_id="org-1")
    state = next(iter(states.saved))
    states.saved[state]["redirect_uri"] = "https://other.example/cb"

    with pytest.raises(OAuthStateInvalidError, match="redirect_uri"):
        await service.complete(provider="google", state=state, code="code", error=None)


@pytest.mark.asyncio()
async def test_http_rejection_is_an_exchange_failure_not_a_connection() -> None:
    service, states, secrets, connections = _service(handler=_ok_handler(payload={"error": "invalid_grant"}, status_code=400))
    await service.begin(plugin_id="gmail", user_id="user-1", org_id="org-1")
    state = next(iter(states.saved))

    with pytest.raises(OAuthExchangeFailedError, match="HTTP 400"):
        await service.complete(provider="google", state=state, code="code", error=None)
    assert secrets.values == {}
    assert connections.records == {}


@pytest.mark.asyncio()
async def test_unreachable_provider_is_an_exchange_failure() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    service, states, _secrets, _connections = _service(handler=handler)
    await service.begin(plugin_id="gmail", user_id="user-1", org_id="org-1")
    state = next(iter(states.saved))

    with pytest.raises(OAuthExchangeFailedError, match="unreachable"):
        await service.complete(provider="google", state=state, code="code", error=None)


@pytest.mark.asyncio()
async def test_non_json_body_is_an_exchange_failure() -> None:
    service, states, _secrets, _connections = _service(handler=lambda _request: httpx.Response(200, text="<html>proxy</html>"))
    await service.begin(plugin_id="gmail", user_id="user-1", org_id="org-1")
    state = next(iter(states.saved))

    with pytest.raises(OAuthExchangeFailedError, match="non-JSON"):
        await service.complete(provider="google", state=state, code="code", error=None)


@pytest.mark.asyncio()
async def test_error_inside_a_200_body_is_still_a_refusal() -> None:
    service, states, secrets, _connections = _service(
        handler=_ok_handler(payload={"error": "invalid_client", "error_description": "bad secret"})
    )
    await service.begin(plugin_id="gmail", user_id="user-1", org_id="org-1")
    state = next(iter(states.saved))

    with pytest.raises(OAuthExchangeFailedError, match="rejected"):
        await service.complete(provider="google", state=state, code="code", error=None)
    assert secrets.values == {}


@pytest.mark.asyncio()
async def test_a_failed_connection_row_removes_the_orphan_secret() -> None:
    """Секрет без строки связи — мёртвый шифротекст, который никто не найдёт."""
    service, states, secrets, _connections = _service(connections=_Connections(fail=True))
    await service.begin(plugin_id="gmail", user_id="user-1", org_id="org-1")
    state = next(iter(states.saved))

    with pytest.raises(OperationalError):
        await service.complete(provider="google", state=state, code="code", error=None)

    assert secrets.values == {}
    assert secrets.deleted == [("user-1", "connector:gmail")]


@pytest.mark.asyncio()
async def test_complete_without_the_box_reports_not_ready() -> None:
    """Ключ убрали между началом входа и callback: не писать открытый токен."""
    states = _States()
    states.saved["issued-state"] = {
        "user_id": "user-1",
        "org_id": "org-1",
        "plugin_id": "gmail",
        "provider": "google",
        "verifier": "v" * 64,
        "redirect_uri": _GOOGLE_REDIRECT,
    }
    service, _states, secrets, _connections = _service(states=states, box=None)

    with pytest.raises(ConnectorNotReadyError):
        await service.complete(provider="google", state="issued-state", code="code", error=None)
    assert secrets.values == {}


# ── disconnect ────────────────────────────────────────────────────────────


@pytest.mark.asyncio()
async def test_disconnect_removes_the_row_and_the_ciphertext() -> None:
    service, _states, secrets, connections = _service()
    connections.records[("user-1", "gmail")] = PluginConnection(plugin_id="gmail", status="connected")
    secrets.values[("user-1", "connector:gmail")] = "v1.aa.bb"

    removed = await service.disconnect(plugin_id="gmail", user_id="user-1")

    assert removed is True
    assert connections.records == {}
    assert secrets.values == {}


@pytest.mark.asyncio()
async def test_disconnect_is_idempotent() -> None:
    service, _states, secrets, connections = _service()
    connections.records[("user-1", "gmail")] = PluginConnection(plugin_id="gmail", status="connected")

    assert await service.disconnect(plugin_id="gmail", user_id="user-1") is True
    assert await service.disconnect(plugin_id="gmail", user_id="user-1") is False
    # Секрет удаляется и при повторном вызове: он мог остаться от прежней версии.
    assert ("user-1", "connector:gmail") in secrets.deleted


@pytest.mark.asyncio()
async def test_disconnect_refuses_an_unknown_connector() -> None:
    service, _states, _secrets, _connections = _service()

    with pytest.raises(ConnectorNotFoundError):
        await service.disconnect(plugin_id="nope", user_id="user-1")


@pytest.mark.asyncio()
async def test_disconnect_requires_a_user() -> None:
    service, _states, _secrets, _connections = _service()

    with pytest.raises(ValueError):
        await service.disconnect(plugin_id="gmail", user_id="")


# ── factory ───────────────────────────────────────────────────────────────


def test_factory_is_closed_without_the_key() -> None:
    """Отсутствие ключа — законное состояние развёртывания, а не ошибка конструктора."""
    service = build_connector_oauth_service(
        _settings(secret_key=None),
        connections=_Connections(),
        secrets=_Secrets(),
        states=_States(),
    )
    assert isinstance(service, ConnectorOAuthService)


def test_factory_accepts_a_configured_key() -> None:
    service = build_connector_oauth_service(
        _settings(),
        connections=_Connections(),
        secrets=_Secrets(),
        states=_States(),
    )
    assert isinstance(service, ConnectorOAuthService)


# ── account label / access token / revoke ─────────────────────────────────


def _routes(
    *,
    access: str = "ya29.fresh",
    refresh: str | None = None,
    token_status: int = 200,
    email: str | None = None,
    userinfo_status: int = 200,
    seen: list[str] | None = None,
) -> Callable[[httpx.Request], httpx.Response]:
    """Провайдер с тремя адресами: token, userinfo, revoke — каждый отвечает своим."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if seen is not None:
            seen.append(f"{request.method} {path}")
        if path.endswith("/userinfo"):
            body = {"email": email} if email else {}
            return httpx.Response(userinfo_status, json=body)
        if path.endswith("/revoke"):
            return httpx.Response(200, json={})
        if token_status != 200:
            return httpx.Response(token_status, json={"error": "invalid_grant"})
        payload: dict[str, Any] = {
            "access_token": access,
            "token_type": "Bearer",
            "expires_in": 3599,
        }
        if refresh is not None:
            payload["refresh_token"] = refresh
        return httpx.Response(200, json=payload)

    return handler


def _sealed(payload: dict[str, Any], *, plugin_id: str = "gmail") -> str:
    return ConnectorSecretBox(_KEY).seal(
        json.dumps(payload).encode("utf-8"),
        aad=secret_aad(user_id="user-1", plugin_id=plugin_id),
    )


def _opened(sealed: str, *, plugin_id: str = "gmail") -> dict[str, Any]:
    raw = ConnectorSecretBox(_KEY).open(sealed, aad=secret_aad(user_id="user-1", plugin_id=plugin_id))
    payload = json.loads(raw.decode("utf-8"))
    assert isinstance(payload, dict)
    return payload


@pytest.mark.asyncio()
async def test_complete_stores_the_account_label_from_userinfo() -> None:
    """«Аккаунт: user@gmail.com» — подпись карточки, и она приходит от провайдера."""
    service, states, _secrets, connections = _service(handler=_routes(email="user@gmail.com"))
    await service.begin(plugin_id="gmail", user_id="user-1", org_id="org-1")
    state = next(iter(states.saved))

    await service.complete(provider="google", state=state, code="auth-code", error=None)

    record = connections.records[("user-1", "gmail")]
    assert record.status == "connected"
    assert record.account_label == "user@gmail.com"


@pytest.mark.asyncio()
async def test_a_broken_userinfo_does_not_break_the_sign_in() -> None:
    """Подпись — удобство, а не условие: без неё связь остаётся connected."""
    service, states, _secrets, connections = _service(handler=_routes(userinfo_status=500))
    await service.begin(plugin_id="gmail", user_id="user-1", org_id="org-1")
    state = next(iter(states.saved))

    await service.complete(provider="google", state=state, code="auth-code", error=None)

    assert connections.records[("user-1", "gmail")].status == "connected"
    assert connections.records[("user-1", "gmail")].account_label is None


@pytest.mark.asyncio()
async def test_a_fresh_access_token_is_returned_without_a_refresh_call() -> None:
    seen: list[str] = []
    service, _states, secrets, _connections = _service(handler=_routes(seen=seen))
    secrets.values[("user-1", "connector:gmail")] = _sealed(
        {
            "access_token": "ya29.cached",
            "refresh_token": "1//refresh",
            "token_type": "Bearer",
            "obtained_at": _NOW.isoformat(),
            "expires_in": 3599,
        }
    )

    token = await service.access_token(plugin_id="gmail", user_id="user-1")

    assert token == "ya29.cached"
    assert seen == [], "a live token must not cost a round trip"


@pytest.mark.asyncio()
async def test_an_expired_access_token_is_refreshed_and_resealed() -> None:
    service, _states, secrets, _connections = _service(handler=_routes(access="ya29.refreshed"))
    secrets.values[("user-1", "connector:gmail")] = _sealed(
        {
            "access_token": "ya29.stale",
            "refresh_token": "1//refresh",
            "token_type": "Bearer",
            "obtained_at": (_NOW - timedelta(hours=2)).isoformat(),
            "expires_in": 3599,
        }
    )

    token = await service.access_token(plugin_id="gmail", user_id="user-1")

    assert token == "ya29.refreshed"
    reopened = _opened(secrets.values[("user-1", "connector:gmail")])
    assert reopened["access_token"] == "ya29.refreshed"
    # Провайдер не выдал новый refresh token — старый обязан остаться живым.
    assert reopened["refresh_token"] == "1//refresh"


@pytest.mark.asyncio()
async def test_a_rejected_refresh_expires_the_connection_instead_of_failing_silently() -> None:
    """Отказ провайдера — это `expired` в витрине, а не повтор ошибки на каждом вызове."""
    service, _states, secrets, connections = _service(handler=_routes(token_status=400))
    connections.records[("user-1", "gmail")] = PluginConnection(plugin_id="gmail", status="connected")
    secrets.values[("user-1", "connector:gmail")] = _sealed(
        {
            "access_token": "ya29.stale",
            "refresh_token": "1//refresh",
            "token_type": "Bearer",
            "obtained_at": (_NOW - timedelta(hours=2)).isoformat(),
            "expires_in": 3599,
        }
    )

    with pytest.raises(ConnectorExpiredError):
        await service.access_token(plugin_id="gmail", user_id="user-1")

    record = connections.records[("user-1", "gmail")]
    assert record.status == "expired"
    assert record.last_error == "refresh_rejected"
    assert ("user-1", "connector:gmail") not in secrets.values


@pytest.mark.asyncio()
async def test_access_token_without_a_secret_is_not_connected() -> None:
    service, _states, _secrets, _connections = _service()

    with pytest.raises(ConnectorNotConnectedError):
        await service.access_token(plugin_id="gmail", user_id="user-1")


@pytest.mark.asyncio()
async def test_disconnect_revokes_the_token_at_the_provider() -> None:
    """«Отключить» снимает и доступ у провайдера, а не только строку в нашей базе."""
    seen: list[str] = []
    service, _states, secrets, connections = _service(handler=_routes(seen=seen))
    connections.records[("user-1", "gmail")] = PluginConnection(plugin_id="gmail", status="connected")
    secrets.values[("user-1", "connector:gmail")] = _sealed(
        {
            "access_token": "ya29.access",
            "refresh_token": "1//refresh",
            "token_type": "Bearer",
            "obtained_at": _NOW.isoformat(),
            "expires_in": 3599,
        }
    )

    assert await service.disconnect(plugin_id="gmail", user_id="user-1") is True

    assert "POST /revoke" in seen
    assert connections.records == {}
    assert ("user-1", "connector:gmail") not in secrets.values


@pytest.mark.asyncio()
async def test_a_failing_revoke_still_disconnects_locally() -> None:
    """Недоступный `/revoke` не оставляет пользователя с доступом внутри Palatium."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/revoke"):
            return httpx.Response(503)
        return httpx.Response(200, json={"access_token": "a", "token_type": "Bearer"})

    service, _states, secrets, connections = _service(handler=handler)
    connections.records[("user-1", "gmail")] = PluginConnection(plugin_id="gmail", status="connected")
    secrets.values[("user-1", "connector:gmail")] = _sealed(
        {"access_token": "ya29.access", "refresh_token": "1//r", "obtained_at": _NOW.isoformat()}
    )

    assert await service.disconnect(plugin_id="gmail", user_id="user-1") is True

    assert connections.records == {}
    assert ("user-1", "connector:gmail") not in secrets.values
