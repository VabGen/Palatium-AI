# src/palatium_ai/core/config/connectors.py

"""Конфигурация OAuth-клиентов и секрет-стора коннекторов (ADR-0043 S4.0/S4.1).

Здесь лежит только то, что может задать **администратор развёртывания**: клиент
приложения у провайдера, ключ шифрования пользовательских токенов и адрес, куда браузер
возвращается после согласия. Токены пользователей — не env: они шифруются в секрет-сторе
по user id (ADR-0043, «Решение по секретам и подключению»).

Ключи необязательны: пустое значение — законное состояние «клиент не настроен», и
    10|каталог честно покажет «Недоступно, обратитесь к администратору» вместо «Войти».
Секреты объявлены ``SecretStr``: даже repr конфига не должен печатать значение.

``CONNECTORS_SECRET_KEY`` — ключ шифрования токенов, а не OAuth-пароль. Без него вход
пользователя не начинается вовсе (fail-closed на ``begin``): незашифрованный токен в
базе был бы хуже, чем честное «вход не настроен».
"""

from __future__ import annotations

from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator

from .base import BaseConfig


def _blank_to_none(value: object) -> object:
    if value is None:
        return None
    if isinstance(value, SecretStr):
        return value if value.get_secret_value().strip() else None
    text = str(value).strip()
    return text or None


def _http_url_or_none(value: object) -> object:
    """Адрес возврата: только абсолютный http(s) с хостом, иначе не задан."""
    cleaned = _blank_to_none(value)
    if cleaned is None or isinstance(cleaned, SecretStr):
        return cleaned
    parsed = urlsplit(str(cleaned))
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        msg = f"CONNECTORS_POST_CONNECT_REDIRECT must be an absolute http(s) URL, got {cleaned!r}"
        raise ValueError(msg)
    return str(cleaned)


class ConnectorsConfig(BaseConfig):
    """OAuth-клиенты, которые администратор регистрирует у провайдера."""

    google_client_id: SecretStr | None = Field(default=None, validation_alias="GOOGLE_OAUTH_CLIENT_ID")
    google_client_secret: SecretStr | None = Field(default=None, validation_alias="GOOGLE_OAUTH_CLIENT_SECRET")
    #: Должен совпадать с зарегистрированным байт в байт, иначе провайдер откажет.
    google_redirect_uri: str | None = Field(default=None, validation_alias="GOOGLE_OAUTH_REDIRECT_URI")

    ms_graph_tenant_id: str | None = Field(default=None, validation_alias="MS_GRAPH_TENANT_ID")
    ms_graph_client_id: SecretStr | None = Field(default=None, validation_alias="MS_GRAPH_CLIENT_ID")
    ms_graph_client_secret: SecretStr | None = Field(default=None, validation_alias="MS_GRAPH_CLIENT_SECRET")
    #: Отдельный redirect URI: у Entra свой адрес callback, и выводить его из Google
    #: нельзя — развёртывание с одним Entra не должно требовать Google-клиента.
    ms_graph_redirect_uri: str | None = Field(default=None, validation_alias="MS_GRAPH_REDIRECT_URI")

    #: Ключ шифрования пользовательских токенов. Хранится вне БД: дамп базы не даёт
    #: доступа к почте. Не задан — вход не начинается (``ConnectorNotReady``).
    secret_key: SecretStr | None = Field(default=None, validation_alias="CONNECTORS_SECRET_KEY")
    #: Сколько живёт ``state`` OAuth-входа. Один вход — один state, повторно он не примется.
    oauth_state_ttl_seconds: int = Field(
        default=600,
        ge=60,
        le=3600,
        validation_alias="CONNECTORS_OAUTH_STATE_TTL_SECONDS",
    )
    #: Таймаут обмена ``code`` на токены: провайдер не должен держать запрос вечно.
    oauth_timeout_seconds: float = Field(
        default=10.0,
        gt=0,
        le=60,
        validation_alias="CONNECTORS_OAUTH_TIMEOUT_SECONDS",
    )
    #: Куда callback возвращает браузер. Пусто — встроенный UI, страница «Плагины»
    #: (``/ui/#/plugins``: путь монтирования SPA + hash-вид; см. ``connectors._DEFAULT_RETURN_TARGET``).
    post_connect_redirect: str | None = Field(
        default=None,
        validation_alias="CONNECTORS_POST_CONNECT_REDIRECT",
    )

    @field_validator(
        "google_client_id",
        "google_client_secret",
        "google_redirect_uri",
        "ms_graph_tenant_id",
        "ms_graph_client_id",
        "ms_graph_client_secret",
        "ms_graph_redirect_uri",
        "secret_key",
        mode="before",
    )
    @classmethod
    def _blank_as_unset(cls, value: object) -> object:
        """Пустая строка в env — «не задано», а не настроенный клиент без значения."""
        return _blank_to_none(value)

    @field_validator("post_connect_redirect", mode="before")
    @classmethod
    def _redirect_as_url(cls, value: object) -> object:
        """Мусор в адресе возврата — ошибка конфигурации, а не тихая замена на /ui."""
        return _http_url_or_none(value)

    @staticmethod
    def _configured(*values: object) -> bool:
        return all(value is not None for value in values)

    def google_configured(self) -> bool:
        """Клиент Google Cloud зарегистрирован: id приложения и его секрет.

        Redirect URI в этот факт не входит: это адрес возврата, а не «есть ли клиент».
        Его отсутствие ловит старт развёртывания (``providers_missing_redirect``), а не
        карточка — иначе пользователь видел бы «Недоступно» из-за настройки, которую
        всё равно может исправить только администратор.
        """
        return self._configured(self.google_client_id, self.google_client_secret)

    def microsoft_configured(self) -> bool:
        """Приложение Entra ID зарегистрировано: Application (client) ID и секрет.

        Тенант не входит в факт: без него берётся ``common`` (мультитенантное
        приложение), поэтому вход возможен и не ломает «зависит только от клиента».
        """
        return self._configured(self.ms_graph_client_id, self.ms_graph_client_secret)

    def configured_providers(self) -> frozenset[str]:
        """Провайдеры, для которых администратор поднял OAuth-клиент."""
        providers: set[str] = set()
        if self.google_configured():
            providers.add("google")
        if self.microsoft_configured():
            providers.add("microsoft")
        return frozenset(providers)

    def providers_missing_redirect(self) -> frozenset[str]:
        """Провайдеры с клиентом, но без redirect URI: вход дойдёт до 409.

        Проверяется на старте развёртывания: пользователь, прошедший согласие и
        вернувшийся в отказ, уже потратил действие, а ошибка — конфигурационная.
        """
        missing: set[str] = set()
        if self.google_configured() and not (self.google_redirect_uri or "").strip():
            missing.add("google")
        if self.microsoft_configured() and not (self.ms_graph_redirect_uri or "").strip():
            missing.add("microsoft")
        return frozenset(missing)

    def ms_graph_tenant_or_common(self) -> str:
        """Тенант Entra ID или ``common``: адрес authorize строится всегда."""
        return (self.ms_graph_tenant_id or "").strip() or "common"

    def secret_key_value(self) -> str | None:
        """Материал ключа шифрования; ``None`` — вход выключен (не «пустой ключ»)."""
        if self.secret_key is None:
            return None
        value = self.secret_key.get_secret_value().strip()
        return value or None

    def oauth_ready_for(self, provider: str) -> bool:
        """Можно ли начать вход у провайдера: клиент, redirect URI и ключ шифрования."""
        if self.secret_key_value() is None:
            return False
        if provider not in self.configured_providers():
            return False
        return provider not in self.providers_missing_redirect()

    def post_connect_redirect_or_none(self) -> str | None:
        """Проверенный адрес возврата (валидатор уже отбросил мусор)."""
        return self.post_connect_redirect


__all__ = ["ConnectorsConfig"]
