# src/palatium_ai/presentation/api/routers/plugins.py

"""Каталог плагинов для UI (`GET /api/plugins`) — ADR-0043 S3/S4.0/S4.1.

Страница плагинов раньше читала мок-витрину в браузере: карточки `installed` были
нарисованы руками и не имели отношения к тому, что развёртывание реально умеет.
Эндпоинт отдаёт тот же каталог, что видит сервер, поэтому карточка «работает»
означает работающий инструмент, а «нужны ключи» — конкретный список ключей.

Два класса — две разные формы ответа:

* встроенный инструмент (PDF/Excel/Word) — ``status="installed"``. У него нет ни
  связи, ни ``admin_configured``, потому что подключать нечего: он уже есть;
* коннектор — ``admin_configured`` (настроил ли админ клиент), ``connection``
  (разрешил ли **вызывающий**) и подпись аккаунта. Одно поле ``installed`` для них
  запрещено моделью: «установлен» ничего не говорит о доступе к чужому ящику.

Ключи окружения — только администратору. Обычному пользователю имя
``GOOGLE_OAUTH_CLIENT_ID`` бесполезно: он не может его задать, а подсказка «принеси
ключ» превращается в ложное действие. Поэтому для не-админа список вырезается, а
карточка говорит «обратитесь к администратору». Поля аккаунта (ящик IMAP) остаются
всем: их заполняет сам пользователь.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from palatium_ai.domain.integrations import PluginEntry, plugin_catalog
from palatium_ai.domain.integrations.connection import PluginConnectionState
from palatium_ai.presentation.resources import get_app_resources
from palatium_ai.presentation.security.deps import get_principal, principal_is_admin

if TYPE_CHECKING:
    from collections.abc import Mapping

    from palatium_ai.domain.integrations.connection import PluginConnection

router = APIRouter()


class PluginCredentialResponse(BaseModel):
    """Один недостающий ключ или поле аккаунта."""

    key: str
    purpose: str
    kind: str
    secret: bool


class PluginCardBase(BaseModel):
    """Общее у двух классов: как называется и что делает кнопка."""

    id: str
    name: str
    description: str
    area: str
    #: ``use`` | ``sign_in`` | ``connect_account`` — решает сервер, браузер рисует.
    action: str
    missing_credentials: list[PluginCredentialResponse]


class BuiltinPluginCardResponse(PluginCardBase):
    """Встроенный инструмент: только факт наличия.

    ``connection`` и ``admin_configured`` здесь отсутствуют намеренно — не ``null``.
    ``null`` читался бы как «состояние неизвестно», а у документа состояние одно.
    """

    kind: Literal["document_tool"]
    status: Literal["installed"] = "installed"


class ConnectorPluginCardResponse(PluginCardBase):
    """Коннектор к внешнему сервису: клиент развёртывания + связь вызывающего."""

    kind: Literal["connector"]
    provider: str
    #: ``True``/``False`` — настроил ли администратор OAuth-клиент; ``None`` — не его
    #: зона (ящик IMAP настраивает пользователь). ``False`` и ``None`` не взаимозаменяемы.
    admin_configured: bool | None
    #: Опубликован ли MCP-сервер. ``False`` + ``connected`` — «аккаунт подключён, но
    #: инструмент ещё не опубликован»; это отдельный факт от «можно ли войти».
    tools_ready: bool
    #: Всегда одно из трёх: отсутствие связи — ``not_connected``, а не ``null``.
    connection: PluginConnectionState
    #: «Аккаунт: user@gmail.com» — подпись из OIDC userinfo, не секрет.
    account_label: str | None = None
    connected_at: datetime | None = None
    expires_at: datetime | None = None
    #: Права, на которые пользователь согласился (или согласится).
    scopes: list[str] = Field(default_factory=list)
    #: Машинная причина: ``not_configured`` / ``account_not_connected`` /
    #: ``session_expired`` / ``tool_not_published``.
    reason: str | None = None


#: Дискриминатор по ``kind``: форма ответа честно разная, а не «все поля, половина null».
PluginCardResponse = Annotated[
    BuiltinPluginCardResponse | ConnectorPluginCardResponse,
    Field(discriminator="kind"),
]


class PluginsResponse(BaseModel):
    items: list[PluginCardResponse]


@router.get("/", response_model=PluginsResponse)
async def list_plugins(request: Request) -> PluginsResponse:
    """Каталог развёртывания + состояние связи вызывающего пользователя.

    ``admin_configured`` выводится из OAuth-клиента в env, ``tools_ready`` — из
    зарегистрированного MCP-сервера. Это два разных факта: клиент, поднятый раньше
    сервера, не запирает вход пользователя, а подключённый аккаунт не выдаётся за
    готовый инструмент, пока сервера нет.
    """
    resources = get_app_resources(request.app)
    principal = get_principal(request)
    connections = await _connections(request, user_id=principal.subject)
    entries = plugin_catalog(
        connector_servers=frozenset(resources.mcp_registry.list_servers()),
        oauth_providers=resources.settings.connectors.configured_providers(),
        connections=connections,
        now=datetime.now(UTC),
    )
    show_deployment_keys = principal_is_admin(request, principal)
    return PluginsResponse(items=[_card(entry, show_deployment_keys=show_deployment_keys) for entry in entries])


async def _connections(request: Request, *, user_id: str) -> Mapping[str, PluginConnection]:
    """Связи вызывающего; без хранилища — пусто (ничего не подключено)."""
    store = get_app_resources(request.app).plugin_connection_store
    if store is None:
        return {}
    records = await store.list_connections(user_id=user_id)
    return {record.plugin_id: record for record in records}


def _credentials(entry: PluginEntry, *, show_deployment_keys: bool) -> list[PluginCredentialResponse]:
    return [
        PluginCredentialResponse(
            key=credential.key,
            purpose=credential.purpose,
            kind=credential.kind,
            secret=credential.secret,
        )
        for credential in entry.missing_credentials
        if show_deployment_keys or credential.kind == "account"
    ]


def _card(entry: PluginEntry, *, show_deployment_keys: bool) -> BuiltinPluginCardResponse | ConnectorPluginCardResponse:
    credentials = _credentials(entry, show_deployment_keys=show_deployment_keys)
    if entry.kind == "document_tool":
        return BuiltinPluginCardResponse(
            kind="document_tool",
            id=entry.id,
            name=entry.name,
            description=entry.description,
            area=entry.area,
            action=entry.action,
            missing_credentials=credentials,
            status="installed",
        )
    return ConnectorPluginCardResponse(
        kind="connector",
        id=entry.id,
        name=entry.name,
        description=entry.description,
        area=entry.area,
        action=entry.action,
        missing_credentials=credentials,
        provider=entry.provider or "",
        admin_configured=entry.admin_configured,
        tools_ready=entry.tools_ready,
        # У коннектора состояние всегда известно: строка каталога — это и есть ответ.
        connection=entry.connection or "not_connected",
        account_label=entry.account_label,
        connected_at=entry.connected_at,
        expires_at=entry.expires_at,
        scopes=list(entry.scopes),
        reason=entry.reason,
    )
