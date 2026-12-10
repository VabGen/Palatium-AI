# tests/unit/test_plugin_catalog.py

"""Каталог плагинов: карточка не обещает действие, которое кончается отказом (ADR-0043).

Мок-витрина во фронте показывала Gmail установленным, хотя OAuth-клиента нет: карточка
обещала действие, которое кончается отказом. S4.0 добавляет второй факт — связь
пользователя — и выводит из двух фактов одно действие. Тесты держат границу между
``False`` («админ не настроил → обратитесь к администратору») и ``None`` («админ тут ни
при чём → форму заполняет пользователь»): перепутать их значит спрятать форму ящика за
сообщением об администраторе.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, get_args

if TYPE_CHECKING:
    from collections.abc import Mapping

from palatium_ai.domain.integrations import (
    PLUGIN_AREAS,
    PluginAction,
    PluginConnection,
    PluginConnectionState,
    PluginEntry,
    PluginKind,
    plugin_catalog,
)

_DOCUMENT_TOOL_IDS = {"pdf", "excel", "word"}
_CONNECTOR_IDS = {"gmail", "calendar", "drive", "outlook", "email"}
_ALL_SERVERS = frozenset({"gmail", "calendar", "drive", "outlook", "email"})
_ALL_PROVIDERS = frozenset({"google", "microsoft"})


def _link(
    plugin_id: str,
    status: PluginConnectionState,
    *,
    account_label: str | None = None,
) -> PluginConnection:
    """Строка связи: состояние и подпись аккаунта, без единого токена."""
    return PluginConnection(
        plugin_id=plugin_id,
        status=status,
        account_label=account_label,
        scopes=("scope.read",),
        secret_ref=None if status != "connected" else f"connector:{plugin_id}",
    )


def _by_id(entries: tuple[PluginEntry, ...]) -> dict[str, PluginEntry]:
    return {entry.id: entry for entry in entries}


def _ready_catalog(
    *,
    connections: Mapping[str, PluginConnection] | None = None,
) -> dict[str, PluginEntry]:
    """Каталог, где администратор настроил всё, что от него зависит."""
    return _by_id(
        plugin_catalog(
            connector_servers=_ALL_SERVERS,
            oauth_providers=_ALL_PROVIDERS,
            connections=connections,
        )
    )


def test_catalog_covers_the_eight_requested_tools() -> None:
    catalog = plugin_catalog()
    assert set(_by_id(catalog)) == _DOCUMENT_TOOL_IDS | _CONNECTOR_IDS
    assert len(catalog) == 8


def test_document_tools_are_usable_without_any_credentials() -> None:
    """Рендерер ответа уже в процессе: «установить» нечего, связь с аккаунтом не нужна."""
    catalog = _by_id(plugin_catalog(connector_servers=frozenset()))

    for plugin_id in _DOCUMENT_TOOL_IDS:
        entry = catalog[plugin_id]
        assert entry.kind == "document_tool"
        assert entry.credential_mode == "none"
        assert entry.admin_configured is True
        assert entry.connection is None
        assert entry.action == "use"
        assert entry.missing_credentials == ()
        assert entry.reason is None


def test_unconfigured_admin_connector_is_unavailable_with_keys() -> None:
    """Клиент не задан — карточка называет администратору, что принести."""
    catalog = _by_id(plugin_catalog(connector_servers=frozenset(), oauth_providers=frozenset()))

    for plugin_id in ("gmail", "calendar", "drive", "outlook"):
        entry = catalog[plugin_id]
        assert entry.kind == "connector"
        assert entry.admin_configured is False
        assert entry.action == "unavailable"
        assert entry.reason == "not_configured"
        assert entry.missing_credentials, f"{plugin_id} must name what is missing"
        assert {credential.kind for credential in entry.missing_credentials} == {"deployment"}


def test_oauth_client_without_its_mcp_server_is_not_configured() -> None:
    """Половина настройки — не настройка: «Войти» без сервера обещает пустой вызов.

    Client id — это про администратора, сервер — про инструмент. Пользователь должен
    видеть, какой из двух шагов не сделан, а не общее «не настроено».
    """
    catalog = _by_id(
        plugin_catalog(
            connector_servers=frozenset({"gmail"}),
            oauth_providers=_ALL_PROVIDERS,
        )
    )
    assert catalog["gmail"].admin_configured is True
    assert catalog["gmail"].tools_ready is True
    assert catalog["drive"].admin_configured is True
    assert catalog["drive"].tools_ready is False
    # Вход возможен раньше сервера: согласие сохраняется, «Использовать» появится позже.
    assert catalog["drive"].connection == "not_connected"
    assert catalog["drive"].action == "sign_in"


def test_outlook_needs_the_microsoft_client_not_the_google_one() -> None:
    catalog = _by_id(
        plugin_catalog(
            connector_servers=_ALL_SERVERS,
            oauth_providers=frozenset({"google"}),
        )
    )
    assert catalog["gmail"].admin_configured is True
    assert catalog["outlook"].admin_configured is False


def test_google_connectors_share_one_oauth_client() -> None:
    """Три сервиса Google — один OAuth-клиент: разъехавшиеся списки ключей нельзя."""
    catalog = _by_id(plugin_catalog())
    keys = {
        plugin_id: {credential.key for credential in catalog[plugin_id].missing_credentials}
        for plugin_id in ("gmail", "calendar", "drive")
    }
    assert keys["gmail"] == keys["calendar"] == keys["drive"]
    assert "GOOGLE_OAUTH_CLIENT_ID" in keys["gmail"]
    assert "GOOGLE_OAUTH_REDIRECT_URI" in keys["gmail"]


def test_configured_connector_asks_for_sign_in_not_for_keys() -> None:
    """Клиент есть, связи нет: ключи не нужны, нужен вход пользователя."""
    gmail = _ready_catalog()["gmail"]

    assert gmail.admin_configured is True
    assert gmail.connection == "not_connected"
    assert gmail.action == "sign_in"
    assert gmail.missing_credentials == ()
    assert gmail.reason == "account_not_connected"


def test_unconfigured_connector_still_names_its_scopes() -> None:
    """Scope показываются до установки: минимальные права — правило ADR, не деталь.

    Чтение, а не запись: отправка письма и создание события — отдельное явное
    расширение scope, а не то, что человек получает по умолчанию.
    """
    catalog = _by_id(plugin_catalog())
    assert catalog["outlook"].scopes == ("openid", "profile", "email", "Mail.Read", "Calendars.Read")
    assert catalog["drive"].scopes == (
        "openid",
        "email",
        "https://www.googleapis.com/auth/drive.readonly",
    )
    assert "https://www.googleapis.com/auth/gmail.send" not in catalog["gmail"].scopes


def test_mailbox_credentials_are_account_data_not_env() -> None:
    """Ящик IMAP — данные пользователя: по ADR-0043 пароль не лежит в env."""
    catalog = _by_id(plugin_catalog())
    email = catalog["email"]

    # Администратор тут ни при чём: даже на пустом развёртывании это не «Недоступно».
    assert email.admin_configured is None
    assert email.action == "connect_account"
    kinds = {credential.key: credential.kind for credential in email.missing_credentials}
    assert kinds["IMAP_HOST"] == "account"
    assert kinds["MAILBOX_PASSWORD"] == "account"

    google_kinds = {credential.key: credential.kind for credential in catalog["gmail"].missing_credentials}
    assert google_kinds["GOOGLE_OAUTH_CLIENT_ID"] == "deployment"


def test_types_expose_areas_actions_and_kinds_to_the_ui() -> None:
    assert set(get_args(PluginAction)) == {"use", "sign_in", "connect_account", "reconnect", "unavailable"}
    assert set(get_args(PluginKind)) == {"document_tool", "connector"}
    assert "productivity" in PLUGIN_AREAS


def test_catalog_order_is_stable() -> None:
    """Порядок карточек не должен прыгать между запросами: UI рисует сетку по нему."""
    assert [entry.id for entry in plugin_catalog()] == [
        "pdf",
        "excel",
        "word",
        "gmail",
        "calendar",
        "drive",
        "outlook",
        "email",
    ]


def test_connected_connector_uses_the_tool() -> None:
    """Связь жива и сервер опубликован — «Использовать», без просьб о ключах."""
    gmail = _ready_catalog(connections={"gmail": _link("gmail", "connected", account_label="user@gmail.com")})["gmail"]

    assert gmail.connection == "connected"
    assert gmail.action == "use"
    assert gmail.missing_credentials == ()
    assert gmail.reason is None
    # Подпись аккаунта — то, что видит человек; токенов в карточке нет.
    assert gmail.account_label == "user@gmail.com"


def test_expired_connector_asks_to_reconnect_tokens_not_keys() -> None:
    """Истёк доступ пользователя: «Переподключить» — и никаких env-ключей в списке."""
    gmail = _ready_catalog(connections={"gmail": _link("gmail", "expired")})["gmail"]

    assert gmail.connection == "expired"
    assert gmail.action == "reconnect"
    assert gmail.missing_credentials == ()
    assert gmail.reason == "session_expired"
    # Подпись прошлой связи не показывается: доступ сломан, карточка просит вход.
    assert gmail.account_label is None


def test_expired_mailbox_asks_for_account_data_again() -> None:
    """У ящика истечение связи — это забытый пароль: форма спрашивает данные заново."""
    email = _ready_catalog(connections={"email": _link("email", "expired")})["email"]

    assert email.action == "reconnect"
    assert {credential.kind for credential in email.missing_credentials} == {"account"}


def test_removed_admin_client_beats_a_stored_connection() -> None:
    """Клиент убрали, а связь осталась: «Войти» соврал бы — доступ уже не выдаётся."""
    catalog = _by_id(
        plugin_catalog(
            connector_servers=_ALL_SERVERS,
            oauth_providers=frozenset(),
            connections={"gmail": _link("gmail", "connected")},
        )
    )
    assert catalog["gmail"].action == "unavailable"
    assert catalog["gmail"].reason == "not_configured"


def test_connection_survives_missing_server_but_card_does_not_promise_a_call() -> None:
    """Аккаунт подключён, сервер ещё не поднят: вход не теряется, кнопка не врёт."""
    catalog = _by_id(
        plugin_catalog(
            connector_servers=frozenset({"gmail"}),
            oauth_providers=_ALL_PROVIDERS,
            connections={"drive": _link("drive", "connected")},
        )
    )
    drive = catalog["drive"]

    assert drive.connection == "connected"
    assert drive.action == "unavailable"
    assert drive.reason == "tool_not_published"
    assert drive.missing_credentials == ()
    # Тот же вход без повторного согласия станет «Использовать», когда сервер появится.
    assert catalog["gmail"].tools_ready is True


def test_connector_without_a_link_is_never_null() -> None:
    """`not_connected` — это ответ, а не отсутствие ответа: UI не гадает по null."""
    for entry in plugin_catalog(oauth_providers=_ALL_PROVIDERS, connector_servers=_ALL_SERVERS):
        if entry.kind == "connector":
            assert entry.connection == "not_connected"
            assert entry.status is None
        else:
            assert entry.connection is None
            assert entry.status == "installed"


def test_document_tools_report_tools_ready() -> None:
    """У документных инструментов нет ни сервера, ни связи — но вызов доступен всегда."""
    for entry in plugin_catalog():
        if entry.kind == "document_tool":
            assert entry.tools_ready is True
            assert entry.provider is None


def test_card_names_the_oauth_provider_for_the_ui() -> None:
    """UI рисует «Войти через Google/Microsoft» по серверному факту, не по id."""
    catalog = _by_id(plugin_catalog())
    assert catalog["gmail"].provider == "google"
    assert catalog["drive"].provider == "google"
    assert catalog["outlook"].provider == "microsoft"
    assert catalog["email"].provider is None
