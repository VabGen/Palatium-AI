"""Контракт возврата после OAuth: путь монтирования SPA + hash-вид «Плагины» (S4.1).

Дефект, который этот тест держит закрытым: callback уводил браузер на ``/ui/plugins``
(query ``connector_status``), а веб-роутер читает **только hash** — ``shellViewFromHash``.
Пустой hash → ``chat``, то есть пользователь после успешного входа оказывался в чате,
``PluginsPage`` не монтировался и тост ``connected`` не появлялся. Путь ``/ui/plugins``
при этом не был ошибкой сервера (FastAPI отдаёт ``index.html`` на любой ``/ui/*``), но
страницей «Плагины» он не был: SPA не разбирает ``pathname``.

Адрес возврата поэтому состоит из двух частей, и обе обязательны:

* ``/ui/`` — куда смонтирован SPA (``presentation/app.py::_mount_chat_ui``);
* ``#/plugins`` — какой вид открыть (``web/src/lib/shellView.ts``).

Фикстура ``fixtures/connector_return_target.json`` — единственный источник истины для
обеих сторон: этот тест сверяет с ней FastAPI-редирект, а
``web/tests/unit/connector-return.test.ts`` — разрешение того же адреса веб-роутером.
Изменение любой стороны без другой валит один из двух тестов.
"""

from __future__ import annotations

import json

from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

from fastapi import FastAPI
from fastapi.testclient import TestClient

from palatium_ai.application.services.connector_oauth_service import ConnectResult
from palatium_ai.core.config.connectors import ConnectorsConfig
from palatium_ai.infrastructure.security.oauth_state_store import state_fingerprint
from palatium_ai.presentation.api.routers import connectors
from palatium_ai.presentation.security.principal import AuthPrincipal

if TYPE_CHECKING:
    import pytest

_STATE = "contract-state-1"
_FINGERPRINT = state_fingerprint(_STATE)
_COOKIE = "palatium_oauth_state"
_FIXTURE = Path(__file__).parent / "fixtures" / "connector_return_target.json"


def _contract() -> dict[str, str]:
    return json.loads(_FIXTURE.read_text(encoding="utf-8"))


class _Service:
    """Минимальный сервис: обмен уже прошёл, редирект — единственное, что здесь важно."""

    async def complete(self, *, provider: str, state: str, code: str | None, error: str | None) -> ConnectResult:
        _ = (state, code, error)
        return ConnectResult(plugin_id="gmail", provider=provider, expires_at=None)


def _client(monkeypatch: pytest.MonkeyPatch, *, post_connect_redirect: str | None = None) -> TestClient:
    app = FastAPI()
    app.include_router(connectors.router, prefix="/api/connectors")
    app.state.settings = SimpleNamespace(
        connectors=ConnectorsConfig(post_connect_redirect=post_connect_redirect),
    )
    resources = SimpleNamespace(connector_oauth_service=_Service())
    monkeypatch.setattr(connectors, "get_app_resources", lambda _app: resources)
    monkeypatch.setattr(
        connectors,
        "get_principal",
        lambda _req: AuthPrincipal(subject="user-1", org_id="org-1", roles=frozenset({"user"})),
    )
    client = TestClient(app, follow_redirects=False)
    client.cookies.set(_COOKIE, _FINGERPRINT, path="/api/connectors")
    return client


def _callback_location(client: TestClient) -> str:
    response = client.get("/api/connectors/google/callback", params={"state": _STATE, "code": "code-1"})
    assert response.status_code == 302
    return response.headers["location"]


def test_default_target_matches_the_shared_contract() -> None:
    """Серверная константа — та же строка, которую проверяет веб-тест."""
    assert _contract()["default_target"] == connectors._DEFAULT_RETURN_TARGET


def test_callback_returns_the_contract_url_for_a_successful_sign_in(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _callback_location(_client(monkeypatch)) == _contract()["example_return"]


def test_return_url_keeps_the_view_hash_and_puts_data_in_the_query(monkeypatch: pytest.MonkeyPatch) -> None:
    """Query перед fragment: иначе статус уедет в hash и ``PluginsPage`` его не прочитает."""
    contract = _contract()
    location = _callback_location(_client(monkeypatch))

    path, separator, fragment = location.partition("#")
    assert separator == "#"
    assert fragment == f"/{contract['view']}"
    assert path.startswith(contract["mount_path"])
    assert contract["status_param"] in path
    assert contract["connector_param"] in path


def test_configured_redirect_keeps_its_own_fragment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Настроенный администратором адрес не переписывается: его hash — его решение."""
    location = _callback_location(_client(monkeypatch, post_connect_redirect="https://ui.example/app?tab=plugins#/mine"))

    assert location == "https://ui.example/app?tab=plugins&connector=gmail&connector_status=connected#/mine"


def test_the_location_carries_no_authorization_code_state_or_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """В адресе возврата — только машинный исход, а не материал входа.

    ``code`` и ``state`` пришли в callback **запросом** и после обмена кода на токены
    не должны переехать в ``Location``: иначе они осели в истории браузера, Referer и
    логах прокси. Проверяем и буквальные имена параметров, и сами значения.
    """
    location = _callback_location(_client(monkeypatch))

    for fragment in ("code=", "state=", "access_token=", "refresh_token=", "token_type="):
        assert fragment not in location, location
    assert _STATE not in location
    assert "code-1" not in location
    assert _FINGERPRINT not in location


def test_the_legacy_path_only_url_would_land_on_chat() -> None:
    """Регресс-страховка: ``/ui/plugins`` без hash — пустой hash, то есть чат.

    Это не проверка реализации, а фиксация причины дефекта: если кто-то снова решит,
    что «путь и так называется plugins», тест покажет, что веб-роутер об этом не знает.
    """
    assert connectors._DEFAULT_RETURN_TARGET != "/ui/plugins"
    assert "#/" in connectors._DEFAULT_RETURN_TARGET
