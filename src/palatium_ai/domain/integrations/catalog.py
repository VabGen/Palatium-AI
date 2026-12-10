# src/palatium_ai/domain/integrations/catalog.py

"""Каталог плагинов: что продукт умеет и что мешает это запустить (ADR-0043 S3/S4.0).

Карточка отвечает на один вопрос — «что произойдёт, если нажать кнопку». Поэтому вместо
флага ``installed`` у неё два независимых факта и выведенное из них действие:

* ``admin_configured`` — настроил ли администратор развёртывания то, что может настроить
  только он (OAuth-клиент Google/Entra). ``None`` — администратор тут ни при чём:
  данные вводит сам пользователь (ящик IMAP/SMTP). ``False`` и ``None`` нельзя путать:
  ``False`` даёт «обратитесь к администратору», ``None`` — форму подключения.
* ``connection`` — состояние связи с аккаунтом пользователя (``connection.py``).
* ``tools_ready`` — опубликован ли MCP-сервер, который эту связь использует. Факт
  отдельный от клиента: администратор мог поднять OAuth-клиент раньше инструмента, и
  вход в такой коннектор уже возможен, а «Использовать» — ещё нет. Смешивать их в одном
  флаге значило бы либо запрещать вход до появления сервера (ровно тот сценарий, когда
  пользователь видит «Недоступно» и не может ничего сделать), либо разрешать вызов
  несуществующего инструмента.

``action`` выводится из них, а не задаётся вызывающим: одно место решает, какую кнопку
видит человек, поэтому таблица состояний проверяется одним тестом на строку.

Каталог — чистый домен: ни I/O, ни чтений env. Развёртывание передаёт факты, которые
знает только оно: какие MCP-серверы подняты, для каких провайдеров есть OAuth-клиент и
какие связи есть у пользователя.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final, Literal

from pydantic import BaseModel, Field

from palatium_ai.domain.integrations.connection import PluginConnection, PluginConnectionState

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
    #: ``installed`` только у встроенного инструмента: у коннектора «установлен» —
    #: не состояние, а заблуждение (его подключают к аккаунту, а не ставят).
    status: Literal["installed"] | None = None
    #: ``True`` — администратор настроил клиент; ``False`` — не настроил;
    #: ``None`` — администратор не нужен (данные вводит пользователь).
    admin_configured: bool | None = None
    #: Опубликован ли MCP-сервер инструмента. ``False`` + ``connected`` — аккаунт
    #: подключён, но вызывать пока нечего: это не «Использовать» и не «Войти».
    tools_ready: bool = True
    #: ``None`` у документных инструментов: связи с аккаунтом у них нет. У коннектора
    #: всегда три значения — «нет связи» это ``not_connected``, а не отсутствие ответа.
    connection: PluginConnectionState | None = None
    #: Какой аккаунт подключён (адрес почты из OIDC userinfo). ``None`` — неизвестен.
    account_label: str | None = Field(default=None, max_length=320)
    connected_at: datetime | None = None
    expires_at: datetime | None = None
    action: PluginAction
    #: Пусто, когда ничего приносить не нужно (``use``, ``sign_in``, oauth-``reconnect``).
    missing_credentials: tuple[PluginCredential, ...] = ()
    #: Права, которые коннектор попросит у провайдера. Показываются до входа:
    #: «минимальный scope» — правило ADR, а не деталь реализации.
    scopes: tuple[str, ...] = ()
    #: Машинная причина (``not_configured`` / ``account_not_connected`` /
    #: ``session_expired`` / ``tool_not_published``); текст для человека собирает UI.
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


@dataclass(frozen=True, slots=True)
class PluginSpec:
    """Статическая часть карточки — то, что не зависит от развёртывания.

    Нужна OAuth-обмену (S4.1): какой провайдер, какие scope просить и допустим ли для
    этого id вход вообще. Выводить это из готовой карточки нельзя — там уже подставлены
    факты развёртывания, и сервис зависел бы от каталога, который сам зависит от сервиса.
    """

    id: str
    kind: PluginKind
    credential_mode: PluginCredentialMode
    provider: PluginProvider | None
    scopes: tuple[str, ...]
    server: str | None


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
    PluginCredential(
        key="MS_GRAPH_REDIRECT_URI",
        purpose="Redirect URI, зарегистрированный у приложения Entra ID (совпасть байт в байт)",
        secret=False,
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
        #: ``openid email`` — чтобы показать «Аккаунт: user@gmail.com». Чтение, не запись:
        #: отправка письма просит ``gmail.modify`` отдельным явным расширением scope.
        scopes=(
            "openid",
            "email",
            "https://www.googleapis.com/auth/gmail.readonly",
        ),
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
        scopes=(
            "openid",
            "email",
            "https://www.googleapis.com/auth/calendar.events.readonly",
        ),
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
        scopes=(
            "openid",
            "email",
            "https://www.googleapis.com/auth/drive.readonly",
        ),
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
        scopes=("openid", "profile", "email", "Mail.Read", "Calendars.Read"),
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
                # Логин — не секрет: его печатают в форме обычным полем и показывают
                # подписью карточки. Секретен только пароль ниже.
                secret=False,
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

#: ``MCP-сервер → id плагина``. Единственное место, где сказано, какой сервер внешний:
#: гейт инструментов агента (``tool_access.py``) и каталог обязаны читать эту карту, а
#: не заводить вторую таблицу «известных коннекторов».
PLUGIN_SPECS_SERVER_MAP: Final[Mapping[str, str]] = {spec.server: spec.id for spec in _CONNECTORS if spec.server is not None}


def plugin_spec(plugin_id: str) -> PluginSpec | None:
    """Статическая строка каталога по id; ``None`` — такого плагина нет."""
    pid = plugin_id.strip()
    if not pid:
        return None
    for spec in _SPECS:
        if spec.id == pid:
            return PluginSpec(
                id=spec.id,
                kind=spec.kind,
                credential_mode=spec.credential_mode,
                provider=spec.provider,
                scopes=spec.scopes,
                server=spec.server,
            )
    return None


def plugin_action(
    *,
    kind: PluginKind,
    credential_mode: PluginCredentialMode,
    admin_configured: bool | None,
    connection: PluginConnectionState | None,
    tools_ready: bool = True,
) -> PluginAction:
    """Таблица состояний кнопки — единственное место, где она решается.

    Порядок проверок значим: неподключённый администратором коннектор не может
    предложить вход, даже если в хранилище осталась старая связь (клиент убрали —
    вход больше не пройдёт, и «Использовать» соврал бы).

    ``connected`` без опубликованного MCP-сервера — ``unavailable``, а не ``use``:
    вход сохраняется (когда сервер появится, та же связь станет ``use`` без повторного
    согласия), но кнопка не обещает вызов, которого не будет.
    """
    if kind == "document_tool":
        return "use"
    if admin_configured is False:
        return "unavailable"
    if connection == "connected":
        return "use" if tools_ready else "unavailable"
    if connection == "expired":
        return "reconnect"
    return "connect_account" if credential_mode == "account_form" else "sign_in"


def _reason(
    action: PluginAction,
    *,
    admin_configured: bool | None,
) -> str | None:
    if action == "unavailable":
        return "not_configured" if admin_configured is False else "tool_not_published"
    if action in {"sign_in", "connect_account"}:
        return "account_not_connected"
    if action == "reconnect":
        return "session_expired"
    return None


def _credentials_for(spec: _Spec, action: PluginAction, reason: str | None) -> tuple[PluginCredential, ...]:
    """Что человеку придётся принести при этом действии.

    OAuth-``reconnect`` ничего не приносит: клиент уже настроен, истёк только доступ
    пользователя. ``account_form``-``reconnect`` приносит данные ящика заново — там
    «переподключить» и значит «ввести пароль ещё раз».

    ``tool_not_published`` тоже ничего не приносит: клиент настроен, а не хватает
    MCP-сервера — это не ключ в env, который можно скопировать.
    """
    if action in {"use", "sign_in"} or reason == "tool_not_published":
        return ()
    if action == "reconnect":
        return spec.credentials if spec.credential_mode == "account_form" else ()
    return spec.credentials


def plugin_catalog(
    *,
    connector_servers: frozenset[str] = frozenset(),
    oauth_providers: frozenset[str] = frozenset(),
    connections: Mapping[str, PluginConnection] | None = None,
    now: datetime | None = None,
) -> tuple[PluginEntry, ...]:
    """Каталог для UI.

    ``connector_servers`` — настроенные MCP-серверы (``MCPRegistry.list_servers()``),
    ``oauth_providers`` — провайдеры, для которых администратор задал OAuth-клиент,
    ``connections`` — связи **вызывающего** пользователя (вся строка, не только статус:
    карточка показывает аккаунт и срок, и второе чтение ради них было бы лишним).
    ``now`` — часы для срока жизни связи; один вызов каталога считается одним мгновением.

    Отсутствие любого факта — не ошибка: карточка честно скажет, чего не хватает.
    """
    clock = now or datetime.now(UTC)
    records = connections or {}
    return tuple(
        _entry(
            spec,
            admin_configured=_admin_configured(spec, oauth_providers),
            tools_ready=_tools_ready(spec, connector_servers),
            connection=records.get(spec.id) if spec.kind == "connector" else None,
            now=clock,
        )
        for spec in _SPECS
    )


def _admin_configured(
    spec: _Spec,
    oauth_providers: frozenset[str],
) -> bool | None:
    """Настроил ли администратор то, что от него зависит.

    Для OAuth-коннектора это **клиент** приложения у провайдера: только он открывает
    вход. Опубликован ли MCP-сервер — другой факт (``tools_ready``), и смешивать их
    нельзя: клиент, поднятый раньше сервера, иначе навсегда запирал бы вход, хотя
    пользователь уже может дать согласие, а сервер догонит. ``None`` у ``account_form``:
    единственный, кто может настроить ящик, — сам пользователь.
    """
    if spec.kind == "document_tool":
        return True
    if spec.credential_mode == "account_form":
        return None
    return spec.provider is not None and spec.provider in oauth_providers


def _tools_ready(spec: _Spec, connector_servers: frozenset[str]) -> bool:
    """Опубликован ли MCP-сервер, который реально выполняет вызовы коннектора."""
    if spec.kind == "document_tool":
        return True
    return spec.server is not None and spec.server in connector_servers


def _entry(
    spec: _Spec,
    *,
    admin_configured: bool | None,
    tools_ready: bool,
    connection: PluginConnection | None,
    now: datetime,
) -> PluginEntry:
    """Собрать карточку: связь → эффективное состояние → действие → что принести."""
    state: PluginConnectionState | None = connection.effective_state(now=now) if connection is not None else None
    if spec.kind == "connector" and state is None:
        # «Связи нет» — это `not_connected`, а не отсутствие ответа: UI не гадает по null.
        state = "not_connected"
    action = plugin_action(
        kind=spec.kind,
        credential_mode=spec.credential_mode,
        admin_configured=admin_configured,
        connection=state,
        tools_ready=tools_ready,
    )
    reason = _reason(action, admin_configured=admin_configured)
    return PluginEntry(
        id=spec.id,
        name=spec.name,
        description=spec.description,
        kind=spec.kind,
        area=spec.area,
        credential_mode=spec.credential_mode,
        provider=spec.provider,
        status="installed" if spec.kind == "document_tool" else None,
        admin_configured=admin_configured,
        tools_ready=tools_ready,
        connection=state,
        # Срок и аккаунт — только у живой связи: у истёкшей дата смерти и адрес уже
        # ничего не объясняют, а карточка всё равно просит вход заново.
        account_label=connection.account_label if state == "connected" and connection is not None else None,
        connected_at=connection.connected_at if connection is not None else None,
        expires_at=connection.expires_at if connection is not None else None,
        action=action,
        missing_credentials=_credentials_for(spec, action, reason),
        scopes=spec.scopes,
        reason=reason,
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
    "PluginSpec",
    "plugin_action",
    "plugin_catalog",
    "plugin_spec",
]
