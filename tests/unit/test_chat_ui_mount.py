"""``/ui`` отдаёт собранное SPA на любом пути, включая точку монтирования (S4.1).

Зачем отдельный тест. Адрес возврата после OAuth — ``/ui/?connector=…&connector_status=…#/plugins``.
Две его половины живут в разных слоях: ``#``-часть браузер **не отправляет** на сервер
(так устроен URL), а ``/ui/`` обязан отдать ``index.html``, иначе браузер получит 404 и
hash никуда не денется — просто показывать будет нечего.

``_mount_chat_ui`` регистрирует три маршрута (``/ui``, ``/ui/``, ``/ui/{path}``), чтобы
F5 и закладки на вложенный путь не ломались: роутинг внутри SPA всё равно hash-based,
поэтому единственный корректный ответ на любой ``/ui*`` — тот же ``index.html``. Тест
фиксирует это на временном ``dist``: реальная сборка в unit-прогоне не нужна.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from palatium_ai.presentation import app as app_module


@pytest.fixture()
def ui_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><div id=root></div>", encoding="utf-8")
    assets = dist / "assets"
    assets.mkdir()
    (assets / "app.js").write_text("console.log(1);", encoding="utf-8")
    monkeypatch.setattr(app_module, "_UI_DIST", dist)

    application = FastAPI()
    app_module._mount_chat_ui(application)
    return TestClient(application)


@pytest.mark.parametrize("path", ("/ui", "/ui/", "/ui/plugins", "/ui/#/plugins"))
def test_every_ui_path_serves_the_single_page_shell(ui_client: TestClient, path: str) -> None:
    """Вложенный путь — не 404: сервер не знает про hash-виды и не должен их разбирать."""
    response = ui_client.get(path)

    assert response.status_code == 200
    assert "id=root" in response.text


def test_built_assets_are_mounted_next_to_the_shell(ui_client: TestClient) -> None:
    response = ui_client.get("/ui/assets/app.js")

    assert response.status_code == 200
    assert "console.log(1);" in response.text


def test_root_redirects_to_the_ui_mount(ui_client: TestClient) -> None:
    response = ui_client.get("/", follow_redirects=False)

    assert response.status_code in {302, 307}
    assert response.headers["location"] == "/ui/"


def test_without_a_built_dist_the_routes_stay_unregistered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Нет сборки — нет маршрутов: приложение не должно отдавать пустую страницу."""
    monkeypatch.setattr(app_module, "_UI_DIST", tmp_path / "missing")
    application = FastAPI()
    app_module._mount_chat_ui(application)
    client = TestClient(application)

    assert client.get("/ui/").status_code == 404
