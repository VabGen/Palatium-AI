# src/palatium_ai/domain/integrations/catalog.py

"""Каталог плагинов: что продукт умеет и что мешает это запустить (ADR-0043 S3/S4.0).

Карточка отвечает на один вопрос — «что произойдёт, если нажать кнопку». Поэтому вместо
флага ``installed`` у неё два независимых факта и выведенное из них действие:

* ``admin_configured`` — настроил ли администратор развёртывания то, что может настроить
  только он (OAuth-клиент Google/Entra). ``None`` — администратор тут ни при чём:
  данные вводит сам пользователь (ящик IMAP/SMTP). ``False`` и ``None`` нельзя путать:
  ``False`` даёт «обратитесь к администратору», ``None`` — форму подключения.
* ``connection`` — состояние связи с аккаунтом пользователя (``connection.py``).

``action`` выводится из них, а не задаётся вызывающим: одно место решает, какую кнопку
видит человек, поэтому таблица состояний проверяется одним тестом на строку.

Каталог — чистый домен: ни I/O, ни чтений env. Развёртывание передаёт факты, которые
знает только оно: какие MCP-серверы подняты, для каких провайдеров есть OAuth-клиент и
какие связи есть у пользователя.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, Literal

from pydantic import BaseModel, Field

from palatium_ai.domain.integrations.connection import PluginConnectionState

if TYPE_CHECKING:
    from collections.abc import Mapping

#: Как коннектор получает доступ. ``none`` — документный инструмент, доступа не нужно.
PluginCredentialMode = Literal["none", "oauth", "account_form"]

#: Чей OAuth-клиент нужен коннектору. ``None`` — OAuth не участвует.
PluginProvider = Literal["google", "microsoft"]

#: Что делает кнопка карточки. Ровно одна строка таблицы состояний на значение.
PluginAction = Literal[
    "use",  # инструмент готов: документный или подключённый коннектор
    "sign_in",  # клиент админа есть, аккаунт ещё не подключён → «Войти»
    "connect_account",  # данные вводит пользователь (ящик) → форма
    "reconnect",  # связь была и истекла → «Переподключить»
    "unavailable",  # админ не настроил клиент → «Недоступно»
]

PluginKind = Literal["document_tool", "connector"]

#: Разделы витрины. Идентификаторы совпадают с ключами фронта (``plugins.cat.*``),
#: чтобы сервер не выдумывал переводы, а UI — второй маппинг.
PLUGIN_AREAS: Final = (
    "productivity",
    "finance",
    "creative",
    "threeD",
    "developer",
    "research",
    "legal",
    "academic",
)
PluginArea = Literal[
    "productivity",
    "finance",
    "creative",
    "threeD",
    "developer",
    "research",
    "legal",
    "academic",
]


class PluginCredential(BaseModel):
    """Одно, чего не хватает для запуска.

    ``kind`` различает две разные просьбы к человеку: ``deployment`` — ключ в окружении
    (OAuth-клиент Google/Entra), ``account`` — данные самого пользователя (ящик IMAP),
    которые по ADR-0043 не лежат в env, а шифруются в хранилище секретов.

    Имена ключей — для администратора и для формы ящика. Обычному пользователю OAuth-
    коннектора они не показываются: там карточка говорит «обратитесь к администратору»
    (``presentation/api/routers/plugins.py`` вырезает список).
    """

    model_config = {"frozen": True}

    key: str = Field(min_length=1, max_length=128)
    purpose: str = Field(min_length=1, max_length=300)
    kind: Literal["deployment", "account"] = "deployment"
    secret: bool = True


class PluginEntry(BaseModel):
    """Карточка каталога: возможность, два факта о готовности и выведенное действие."""

    model_config = {"frozen": True}

    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=300)
    kind: PluginKind
    area: PluginArea
    credential_mode: PluginCredentialMode
    provider: PluginProvider | None = None
    #: ``True`` — администратор настроил клиент; ``False`` — не настроил;
    #: ``None`` — администратор не нужен (данные вводит пользователь).
    admin_configured: bool | None = None
    #: ``None`` у документных инструментов: связи с аккаунтом у них нет.
    connection: PluginConnectionState | None = None
    action: PluginAction
    #: Пусто, когда ничего приносить не нужно (``use``, ``sign_in``, oauth-``reconnect``).
    missing_credentials: tuple[PluginCredential, ...] = ()
    #: Права, которые коннектор попросит у провайдера. Показываются до входа:
    #: «минимальный scope» — правило ADR, а не деталь реализации.
    scopes: tuple[str, ...] = ()
    #: Машинная причина (``not_configured`` / ``account_not_connected`` /
    #: ``session_expired``); текст для человека собирает UI, а не сервер.
    reason: str | None = Field(default=None, max_length=64)


@dataclass(frozen=True, slots=True)
class _Spec:
    """Строка каталога до подстановки фактов. ``server`` — id MCP-сервера."""

    id: str
    name: str
    description: str
    kind: PluginKind
    area: PluginArea
    server: str | None = None
    provider: PluginProvider | None = None
    credentials: tuple[PluginCredential, ...] = field(default_factory=tuple)
    scopes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def credential_mode(self) -> PluginCredentialMode:
        if self.kind == "document_tool":
            return "none"
        if self.provider is None:
            return "account_form"
        return "oauth"


#: Общий OAuth-клиент Google Cloud: Gmail, Calendar и Drive — один клиент, три scope.
_GOOGLE_CLIENT: Final = (
    PluginCredential(
        key="GOOGLE_OAUTH_CLIENT_ID",
        purpose="OAuth-клиент Google Cloud (Gmail/Calendar/Drive API) — id приложения",
    ),
    PluginCredential(
        key="GOOGLE_OAUTH_CLIENT_SECRET",
        purpose="Секрет того же OAuth-клиента Google Cloud",
    ),
    PluginCredential(
        key="GOOGLE_OAUTH_REDIRECT_URI",
        purpose="Redirect URI, зарегистрированный у OAuth-клиента (должен совпасть байт в байт)",
        secret=False,
    ),
)

#: Приложение Entra ID на тенант заказчика: Outlook работает через Microsoft Graph.
_GRAPH_CLIENT: Final = (
    PluginCredential(
        key="MS_GRAPH_TENANT_ID",
        purpose="Тенант Entra ID, в котором зарегистрировано приложение Palatium",
        secret=False,
    ),
    PluginCredential(
        key="MS_GRAPH_CLIENT_ID",
        purpose="Application (client) ID приложения Entra ID",
    ),
    PluginCredential(
        key="MS_GRAPH_CLIENT_SECRET",
        purpose="Секрет приложения Entra ID (client credentials)",
    ),
)

#: Документные инструменты: рендерер ответа уже в процессе (ADR-0018/0041), плагин
#: не нужен и «устанавливать» нечего — карточка честно говорит «работает».
_DOCUMENT_TOOLS: Final[tuple[_Spec, ...]] = (
    _Spec(
        id="pdf",
        name="PDF",
        description="PDF document tool",
        kind="document_tool",
        area="productivity",
    ),
    _Spec(
        id="excel",
        name="Excel",
        description="Advanced spreadsheet work",
        kind="document_tool",
        area="productivity",
    ),
    _Spec(
        id="word",
        name="Word",
        description="Word editing tool",
        kind="document_tool",
        area="productivity",
    ),
)

#: Коннекторы. OAuth-клиент задаёт администратор; ящик IMAP настраивает пользователь.
_CONNECTORS: Final[tuple[_Spec, ...]] = (
    _Spec(
        id="gmail",
        name="Gmail",
        description="Gmail management tool",
        kind="connector",
        area="productivity",
        server="gmail",
        provider="google",
        credentials=_GOOGLE_CLIENT,
        scopes=("https://www.googleapis.com/auth/gmail.modify",),
    ),
    _Spec(
        id="calendar",
        name="Google Calendar",
        description="Google Calendar tool",
        kind="connector",
        area="productivity",
        server="calendar",
        provider="google",
        credentials=_GOOGLE_CLIENT,
        scopes=("https://www.googleapis.com/auth/calendar.events",),
    ),
    _Spec(
        id="drive",
        name="Google Drive",
        description="Google Drive tool",
        kind="connector",
        area="productivity",
        server="drive",
        provider="google",
        credentials=_GOOGLE_CLIENT,
        scopes=("https://www.googleapis.com/auth/drive.readonly",),
    ),
    _Spec(
        id="outlook",
        name="Outlook",
        description="Outlook mail tools",
        kind="connector",
        area="productivity",
        server="outlook",
        provider="microsoft",
        credentials=_GRAPH_CLIENT,
        scopes=("Mail.Read", "Mail.Send", "Calendars.ReadWrite"),
    ),
    _Spec(
        id="email",
        name="Email",
        description="Email tool for connecting multiple mailboxes",
        kind="connector",
        area="productivity",
        server="email",
        credentials=(
            PluginCredential(
                key="IMAP_HOST",
                purpose="IMAP-сервер ящика: адрес и порт",
                kind="account",
                secret=False,
            ),
            PluginCredential(
                key="SMTP_HOST",
                purpose="SMTP-сервер ящика: адрес и порт",
                kind="account",
                secret=False,
            ),
            PluginCredential(
                key="MAILBOX_LOGIN",
                purpose="Логин ящика",
                kind="account",
            ),
            PluginCredential(
                key="MAILBOX_PASSWORD",
                purpose="Пароль приложения или OAuth-токен ящика (шифруется, не в env)",
                kind="account",
            ),
        ),
        scopes=("IMAP", "SMTP"),
    ),
)

_SPECS: Final[tuple[_Spec, ...]] = (*_DOCUMENT_TOOLS, *_CONNECTORS)


def plugin_action(
    *,
    kind: PluginKind,
    credential_mode: PluginCredentialMode,
    admin_configured: bool | None,
    connection: PluginConnectionState | None,
) -> PluginAction:
    """Таблица состояний кнопки — единственное место, где она решается.

    Порядок проверок значим: неподключённый администратором коннектор не может
    предложить вход, даже если в хранилище осталась старая связь (клиент убрали —
    вход больше не пройдёт, и «Использовать» соврал бы).
    """
    if kind == "document_tool":
        return "use"
    if admin_configured is False:
        return "unavailable"
    if connection == "connected":
        return "use"
    if connection == "expired":
        return "reconnect"
    return "connect_account" if credential_mode == "account_form" else "sign_in"


def _reason(action: PluginAction) -> str | None:
    if action == "unavailable":
        return "not_configured"
    if action in {"sign_in", "connect_account"}:
        return "account_not_connected"
    if action == "reconnect":
        return "session_expired"
    return None


def _credentials_for(spec: _Spec, action: PluginAction) -> tuple[PluginCredential, ...]:
    """Что человеку придётся принести при этом действии.

    OAuth-``reconnect`` ничего не приносит: клиент уже настроен, истёк только доступ
    пользователя. ``account_form``-``reconnect`` приносит данные ящика заново — там
    «переподключить» и значит «ввести пароль ещё раз».
    """
    if action == "use":
        return ()
    if action == "reconnect":
        return spec.credentials if spec.credential_mode == "account_form" else ()
    if action == "sign_in":
        return ()
    return spec.credentials


def plugin_catalog(
    *,
    connector_servers: frozenset[str] = frozenset(),
    oauth_providers: frozenset[str] = frozenset(),
    connections: Mapping[str, PluginConnectionState] | None = None,
) -> tuple[PluginEntry, ...]:
    """Каталог для UI.

    ``connector_servers`` — настроенные MCP-серверы (``MCPRegistry.list_servers()``),
    ``oauth_providers`` — провайдеры, для которых администратор задал OAuth-клиент,
    ``connections`` — уже приведённые к эффективному состоянию связи пользователя.
    Отсутствие любого факта — не ошибка: карточка честно скажет, чего не хватает.
    """
    states = connections or {}
    return tuple(
        _entry(
            spec,
            admin_configured=_admin_configured(spec, connector_servers, oauth_providers),
            connection=states.get(spec.id) if spec.kind == "connector" else None,
        )
        for spec in _SPECS
    )


def _admin_configured(
    spec: _Spec,
    connector_servers: frozenset[str],
    oauth_providers: frozenset[str],
) -> bool | None:
    """Настроил ли администратор то, что от него зависит.

    Для OAuth-коннектора нужны обе половины: зарегистрированный MCP-сервер и OAuth-клиент.
    Клиент без сервера дал бы «Войти», после которого вызывать нечего, — ровно тот обман,
    который этот слайс убирает. ``None`` у ``account_form``: единственный, кто может
    настроить ящик, — сам пользователь.
    """
    if spec.kind == "document_tool":
        return True
    if spec.credential_mode == "account_form":
        return None
    server_ready = spec.server is not None and spec.server in connector_servers
    provider_ready = spec.provider is not None and spec.provider in oauth_providers
    return server_ready and provider_ready


def _entry(
    spec: _Spec,
    *,
    admin_configured: bool | None,
    connection: PluginConnectionState | None,
) -> PluginEntry:
    action = plugin_action(
        kind=spec.kind,
        credential_mode=spec.credential_mode,
        admin_configured=admin_configured,
        connection=connection,
    )
    return PluginEntry(
        id=spec.id,
        name=spec.name,
        description=spec.description,
        kind=spec.kind,
        area=spec.area,
        credential_mode=spec.credential_mode,
        provider=spec.provider,
        admin_configured=admin_configured,
        connection=connection,
        action=action,
        missing_credentials=_credentials_for(spec, action),
        scopes=spec.scopes,
        reason=_reason(action),
    )


__all__ = [
    "PLUGIN_AREAS",
    "PluginAction",
    "PluginArea",
    "PluginCredential",
    "PluginCredentialMode",
    "PluginEntry",
    "PluginKind",
    "PluginProvider",
    "plugin_action",
    "plugin_catalog",
]
