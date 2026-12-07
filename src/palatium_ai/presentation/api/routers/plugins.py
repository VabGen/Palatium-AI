# src/palatium_ai/presentation/api/routers/plugins.py

"""Каталог плагинов для UI (`GET /api/plugins`) — ADR-0043 S3/S4.0.

Страница плагинов раньше читала мок-витрину в браузере: карточки `installed` были
нарисованы руками и не имели отношения к тому, что развёртывание реально умеет.
Эндпоинт отдаёт тот же каталог, что видит сервер, поэтому карточка «работает»
означает работающий инструмент, а «нужны ключи» — конкретный список ключей.

S4.0 добавляет второй факт — связь **вызывающего** с коннектором. Два ответа на два
разных вопроса («настроил ли админ» и «разрешил ли пользователь») и выведенное из них
действие кнопки: ``unavailable`` / ``sign_in`` / ``connect_account`` / ``use`` /
``reconnect``. Пока OAuth-обмена нет (S4.1), ``connected`` в проде недостижимо: строку
связи в этой итерации умеет создать только тестовая фикстура.

Ключи окружения — только администратору. Обычному пользователю имя
``GOOGLE_OAUTH_CLIENT_ID`` бесполезно: он не может его задать, а подсказка «принеси
ключ» превращается в ложное действие. Поэтому для не-админа список вырезается, а
карточка говорит «обратитесь к администратору». Поля аккаунта (ящик IMAP) остаются
всем: их заполняет сам пользователь.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel

from palatium_ai.domain.integrations import PluginEntry, plugin_catalog
from palatium_ai.domain.integrations.connection import effective_states
from palatium_ai.presentation.resources import get_app_resources
from palatium_ai.presentation.security.deps import get_principal, principal_is_admin

router = APIRouter()


class PluginCredentialResponse(BaseModel):
    """Один недостающий ключ или поле аккаунта."""

    key: str
    purpose: str
    kind: str
    secret: bool


class PluginCardResponse(BaseModel):
    """Карточка витрины: два факта готовности и выведенное из них действие."""

    id: str
    name: str
    description: str
    kind: str
    area: str
    #: ``True``/``False`` — настроил ли администратор OAuth-клиент; ``None`` — не его
    #: зона (ящик IMAP настраивает пользователь). ``False`` и ``None`` не взаимозаменяемы.
    admin_configured: bool | None
    #: ``None`` у документных инструментов: связи с аккаунтом у них нет.
    connection: str | None
    #: ``use`` | ``sign_in`` | ``connect_account`` | ``reconnect`` | ``unavailable``
    action: str
    missing_credentials: list[PluginCredentialResponse]
    scopes: list[str]
    reason: str | None


class PluginsResponse(BaseModel):
    items: list[PluginCardResponse]


@router.get("/", response_model=PluginsResponse)
async def list_plugins(request: Request) -> PluginsResponse:
    """Каталог развёртывания + состояние связи вызывающего пользователя.

    ``admin_configured`` выводится из OAuth-клиента в env **и** зарегистрированного
    MCP-сервера: половина из них дала бы «Войти», после которого нечего вызывать.
    """
    resources = get_app_resources(request.app)
    principal = get_principal(request)
    connections = await _connection_states(request, user_id=principal.subject)
    entries = plugin_catalog(
        connector_servers=frozenset(resources.mcp_registry.list_servers()),
        oauth_providers=resources.settings.connectors.configured_providers(),
        connections=connections,
    )
    show_deployment_keys = principal_is_admin(request, principal)
    return PluginsResponse(items=[_card(entry, show_deployment_keys=show_deployment_keys) for entry in entries])


async def _connection_states(request: Request, *, user_id: str) -> dict[str, str]:
    """Эффективные состояния связей вызывающего; без хранилища — пусто (не подключено)."""
    store = get_app_resources(request.app).plugin_connection_store
    if store is None:
        return {}
    records = await store.list_connections(user_id=user_id)
    return dict(effective_states(records, now=datetime.now(UTC)))


def _card(entry: PluginEntry, *, show_deployment_keys: bool) -> PluginCardResponse:
    return PluginCardResponse(
        id=entry.id,
        name=entry.name,
        description=entry.description,
        kind=entry.kind,
        area=entry.area,
        admin_configured=entry.admin_configured,
        connection=entry.connection,
        action=entry.action,
        missing_credentials=[
            PluginCredentialResponse(
                key=credential.key,
                purpose=credential.purpose,
                kind=credential.kind,
                secret=credential.secret,
            )
            for credential in entry.missing_credentials
            if show_deployment_keys or credential.kind == "account"
        ],
        scopes=list(entry.scopes),
        reason=entry.reason,
    )
