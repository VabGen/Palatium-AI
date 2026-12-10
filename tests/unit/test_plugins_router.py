# tests/unit/test_plugins_router.py

"""`GET /api/plugins`: два факта готовности и действие кнопки (ADR-0043 S3/S4.0).

Проверяется проводка, а не формат каталога: то же развёртывание без OAuth-клиента обязано
вернуть ``admin_configured=false``/«Недоступно», с клиентом — «Войти», а связь
пользователя приходит из хранилища, а не рисуется фронтом.

Отдельно проверяется утечка: имена env-ключей видит только администратор. Обычному
пользователю они бесполезны (он не может их задать), а карточка «Нужно:
GOOGLE_OAUTH_CLIENT_ID» превращала отказ развёртывания в задачу пользователя.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from palatium_ai.core.config.connectors import ConnectorsConfig
from palatium_ai.domain.integrations import PluginConnection
from palatium_ai.presentation.api.routers import plugins
from palatium_ai.presentation.security.principal import AuthPrincipal

if TYPE_CHECKING:
    from collections.abc import Sequence

    import pytest


class _Connections:
    """Фейковый ``PluginConnectionStorePort``: отдаёт подготовленные записи."""

    def __init__(self, records: Sequence[PluginConnection] = ()) -> None:
        self._records = tuple(records)
        self.asked_for: list[str] = []

    async def list_connections(self, *, user_id: str) -> tuple[PluginConnection, ...]:
        self.asked_for.append(user_id)
        return self._records


def _settings(*, google: bool = False, microsoft: bool = False) -> SimpleNamespace:
    """Конфиг развёртывания: клиент задан, только если тест просил."""

    def value(present: bool) -> str | None:
        return "configured-value" if present else None

    return SimpleNamespace(
        connectors=ConnectorsConfig(
            google_client_id=value(google),
            google_client_secret=value(google),
            google_redirect_uri=value(google),
            ms_graph_tenant_id=value(microsoft),
            ms_graph_client_id=value(microsoft),
            ms_graph_client_secret=value(microsoft),
        )
    )


def _client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    servers: list[str],
    settings: SimpleNamespace | None = None,
    connections: _Connections | None = None,
    roles: frozenset[str] = frozenset({"user"}),
    admin_roles: frozenset[str] = frozenset({"admin"}),
) -> TestClient:
    app = FastAPI()
    app.include_router(plugins.router, prefix="/plugins")
    registry = SimpleNamespace(list_servers=lambda: list(servers))
    resources = SimpleNamespace(
        mcp_registry=registry,
        settings=settings if settings is not None else _settings(),
        plugin_connection_store=connections,
    )
    app.state.security_config = SimpleNamespace(admin_role_set=admin_roles)
    monkeypatch.setattr(plugins, "get_app_resources", lambda _app: resources)
    monkeypatch.setattr(
        plugins,
        "get_principal",
        lambda _req: AuthPrincipal(subject="user-1", org_id="org-1", roles=roles),
    )
    return TestClient(app)


def _item(body: dict[str, Any], plugin_id: str) -> dict[str, Any]:
    items = body["items"]
    assert isinstance(items, list)
    return next(item for item in items if item["id"] == plugin_id)


def _keys(card: dict[str, Any]) -> set[str]:
    credentials = card["missing_credentials"]
    assert isinstance(credentials, list)
    return {credential["key"] for credential in credentials}


def test_without_oauth_client_connectors_are_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, servers=["edms", "analytics"])

    response = client.get("/plugins/")

    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 8
    gmail = _item(body, "gmail")
    assert gmail["admin_configured"] is False
    assert gmail["connection"] == "not_connected"
    assert gmail["action"] == "unavailable"
    assert gmail["reason"] == "not_configured"
    assert _item(body, "pdf")["action"] == "use"


def test_builtin_tools_carry_status_and_no_connection_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    """Встроенный инструмент отдаёт `status: installed` и не имеет connection/admin_configured.

    Не `null`, а именно отсутствие: `null` читался бы как «состояние неизвестно», и UI
    снова начал бы спрашивать «подключено?» у PDF.
    """
    client = _client(monkeypatch, servers=[])

    pdf = _item(client.get("/plugins/").json(), "pdf")

    assert pdf["kind"] == "document_tool"
    assert pdf["status"] == "installed"
    assert "connection" not in pdf
    assert "admin_configured" not in pdf
    assert "scopes" not in pdf


def test_configured_client_asks_the_user_to_sign_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """Клиент админа есть, связи нет: действие — вход, а не список ключей."""
    client = _client(
        monkeypatch,
        servers=["edms", "gmail", "calendar", "drive", "outlook"],
        settings=_settings(google=True, microsoft=True),
    )

    body = client.get("/plugins/").json()

    gmail = _item(body, "gmail")
    assert gmail["admin_configured"] is True
    assert gmail["connection"] == "not_connected"
    assert gmail["action"] == "sign_in"
    assert gmail["missing_credentials"] == []
    assert _item(body, "pdf")["action"] == "use"


def test_ordinary_user_never_sees_environment_key_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """«Нужно: GOOGLE_OAUTH_CLIENT_ID» — задача администратора, не пользователя."""
    client = _client(monkeypatch, servers=[], roles=frozenset({"user"}))

    gmail = _item(client.get("/plugins/").json(), "gmail")

    assert gmail["admin_configured"] is False
    assert gmail["action"] == "unavailable"
    assert _keys(gmail) == set()


def test_admin_sees_the_keys_they_must_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """Администратору список нужен: без него он не знает, что принести в env."""
    client = _client(monkeypatch, servers=[], roles=frozenset({"admin"}))

    gmail = _item(client.get("/plugins/").json(), "gmail")

    assert "GOOGLE_OAUTH_CLIENT_ID" in _keys(gmail)
    assert "GOOGLE_OAUTH_CLIENT_SECRET" in _keys(gmail)


def test_mailbox_fields_stay_visible_to_the_user(monkeypatch: pytest.MonkeyPatch) -> None:
    """Данные ящика заполняет сам пользователь — это не env администратора."""
    client = _client(monkeypatch, servers=[], roles=frozenset({"user"}))

    email = _item(client.get("/plugins/").json(), "email")

    assert email["admin_configured"] is None
    assert email["action"] == "connect_account"
    assert {"IMAP_HOST", "MAILBOX_PASSWORD"} <= _keys(email)


def test_response_never_carries_secret_material(monkeypatch: pytest.MonkeyPatch) -> None:
    """Только булев факт: ни значения клиента, ни его хвоста, ни длины."""
    client = _client(
        monkeypatch,
        servers=["gmail"],
        settings=_settings(google=True),
        roles=frozenset({"admin"}),
    )

    raw = client.get("/plugins/").text

    assert "configured-value" not in raw
    gmail = _item(client.get("/plugins/").json(), "gmail")
    assert gmail["admin_configured"] is True
    assert gmail["missing_credentials"] == []


def test_connected_user_gets_use_and_the_store_is_asked_for_that_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connections = _Connections([PluginConnection(plugin_id="gmail", status="connected")])
    client = _client(
        monkeypatch,
        servers=["gmail"],
        settings=_settings(google=True),
        connections=connections,
    )

    gmail = _item(client.get("/plugins/").json(), "gmail")

    assert gmail["connection"] == "connected"
    assert gmail["action"] == "use"
    assert connections.asked_for == ["user-1"], "the catalog must read the *caller's* links"


def test_expired_connection_asks_for_reconnect(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refresh token истёк — карточка обязана предложить переподключение."""
    connections = _Connections(
        [
            PluginConnection(
                plugin_id="gmail",
                status="connected",
                expires_at=datetime.now(UTC) - timedelta(minutes=1),
            )
        ]
    )
    client = _client(
        monkeypatch,
        servers=["gmail"],
        settings=_settings(google=True),
        connections=connections,
    )

    gmail = _item(client.get("/plugins/").json(), "gmail")

    assert gmail["connection"] == "expired"
    assert gmail["action"] == "reconnect"
    assert gmail["missing_credentials"] == [], "the client is configured; only the user's token died"


def test_a_connection_for_another_connector_does_not_leak(monkeypatch: pytest.MonkeyPatch) -> None:
    connections = _Connections([PluginConnection(plugin_id="drive", status="connected")])
    client = _client(
        monkeypatch,
        servers=["gmail", "drive"],
        settings=_settings(google=True),
        connections=connections,
    )

    body = client.get("/plugins/").json()

    assert _item(body, "drive")["action"] == "use"
    assert _item(body, "gmail")["action"] == "sign_in"


def test_unavailable_wins_over_a_stale_stored_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    """Клиент убрали из env, связь в базе осталась: «Использовать» было бы ложью."""
    connections = _Connections([PluginConnection(plugin_id="gmail", status="connected")])
    client = _client(monkeypatch, servers=["gmail"], connections=connections)

    gmail = _item(client.get("/plugins/").json(), "gmail")

    assert gmail["admin_configured"] is False
    assert gmail["action"] == "unavailable"


def test_missing_store_means_not_connected(monkeypatch: pytest.MonkeyPatch) -> None:
    """Без хранилища карточка не выдумывает связь: fail-closed в «не подключено»."""
    client = _client(
        monkeypatch,
        servers=["gmail"],
        settings=_settings(google=True),
        connections=None,
    )

    gmail = _item(client.get("/plugins/").json(), "gmail")

    assert gmail["connection"] == "not_connected"
    assert gmail["action"] == "sign_in"


def test_account_label_reaches_the_card_but_secret_ref_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Подпись аккаунта — для человека; адрес секрета — внутренняя деталь.

    `secret_ref` не секрет, но и не данные витрины: лишнее поле в ответе — это лишний
    канал, через который однажды утечёт не то.
    """
    connections = _Connections(
        [
            PluginConnection(
                plugin_id="gmail",
                status="connected",
                account_label="user@gmail.com",
                secret_ref="connector:gmail",
                scopes=("https://www.googleapis.com/auth/gmail.readonly",),
            )
        ]
    )
    client = _client(
        monkeypatch,
        servers=["gmail"],
        settings=_settings(google=True),
        connections=connections,
    )

    response = client.get("/plugins/")
    gmail = _item(response.json(), "gmail")

    assert gmail["account_label"] == "user@gmail.com"
    # Права — из каталога: карточка показывает, что попросит вход, а не что записала строка.
    assert "https://www.googleapis.com/auth/gmail.readonly" in gmail["scopes"]
    assert "secret_ref" not in gmail
    assert "connector:gmail" not in response.text
