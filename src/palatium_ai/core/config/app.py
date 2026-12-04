# src/palatium_ai/core/config/app.py

"""Модуль app содержит класс AppConfig, который наследуется от BaseConfig и содержит настройки приложения."""

from typing import Final, Literal

from pydantic import Field

from .base import BaseConfig

# Closed allowlist — typos must not fall through to "lab" behaviour (ADR / 020).
KNOWN_ENVIRONMENTS: Final[frozenset[str]] = frozenset({"development", "staging", "production"})
DEPLOYED_ENVIRONMENTS: Final[frozenset[str]] = frozenset({"staging", "production"})
EnvironmentName = Literal["development", "staging", "production"]


class AppConfig(BaseConfig):
    """Общие настройки приложения."""

    name: str = Field(default="palatium-ai", validation_alias="APP_NAME")
    host: str = Field(default="127.0.0.1", validation_alias="APP_HOST")
    port: int = Field(default=8000, validation_alias="APP_PORT")
    version: str = Field(default="0.1.0", validation_alias="APP_VERSION")
    environment: EnvironmentName = Field(default="development", validation_alias="ENVIRONMENT")
