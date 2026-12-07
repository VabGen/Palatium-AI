# src/palatium_ai/core/config/connectors.py

"""Конфигурация OAuth-клиентов коннекторов (ADR-0043 S4.0).

Здесь лежит только то, что может задать **администратор развёртывания**: клиент
приложения у провайдера. Токены пользователей — не env: они шифруются в секрет-сторе по
user id (ADR-0043, «Решение по секретам и подключению»).

Ключи необязательны: пустое значение — законное состояние «клиент не настроен», и
каталог честно покажет «Недоступно, обратитесь к администратору» вместо «Войти».
Секреты объявлены ``SecretStr``: даже repr конфига не должен печатать значение.
"""

from __future__ import annotations

from pydantic import Field, SecretStr, field_validator

from .base import BaseConfig


def _blank_to_none(value: object) -> object:
    if value is None:
        return None
    if isinstance(value, SecretStr):
        return value if value.get_secret_value().strip() else None
    text = str(value).strip()
    return text or None


class ConnectorsConfig(BaseConfig):
    """OAuth-клиенты, которые администратор регистрирует у провайдера."""

    google_client_id: SecretStr | None = Field(default=None, validation_alias="GOOGLE_OAUTH_CLIENT_ID")
    google_client_secret: SecretStr | None = Field(default=None, validation_alias="GOOGLE_OAUTH_CLIENT_SECRET")
    #: Должен совпадать с зарегистрированным байт в байт, иначе провайдер откажет.
    google_redirect_uri: str | None = Field(default=None, validation_alias="GOOGLE_OAUTH_REDIRECT_URI")

    ms_graph_tenant_id: str | None = Field(default=None, validation_alias="MS_GRAPH_TENANT_ID")
    ms_graph_client_id: SecretStr | None = Field(default=None, validation_alias="MS_GRAPH_CLIENT_ID")
    ms_graph_client_secret: SecretStr | None = Field(default=None, validation_alias="MS_GRAPH_CLIENT_SECRET")

    @field_validator(
        "google_client_id",
        "google_client_secret",
        "google_redirect_uri",
        "ms_graph_tenant_id",
        "ms_graph_client_id",
        "ms_graph_client_secret",
        mode="before",
    )
    @classmethod
    def _blank_as_unset(cls, value: object) -> object:
        """Пустая строка в env — «не задано», а не настроенный клиент без значения."""
        return _blank_to_none(value)

    @staticmethod
    def _configured(*values: object) -> bool:
        return all(value is not None for value in values)

    def google_configured(self) -> bool:
        """Все три части Google-клиента заданы: иначе вход провайдер не примет."""
        return self._configured(self.google_client_id, self.google_client_secret, self.google_redirect_uri)

    def microsoft_configured(self) -> bool:
        """Все три части приложения Entra ID заданы."""
        return self._configured(self.ms_graph_tenant_id, self.ms_graph_client_id, self.ms_graph_client_secret)

    def configured_providers(self) -> frozenset[str]:
        """Провайдеры, для которых администратор поднял OAuth-клиент."""
        providers: set[str] = set()
        if self.google_configured():
            providers.add("google")
        if self.microsoft_configured():
            providers.add("microsoft")
        return frozenset(providers)


__all__ = ["ConnectorsConfig"]
