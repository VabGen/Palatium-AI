# src/palatium_ai/core/config/base.py

"""Базовый класс для всех конфигураций."""

import os

from collections.abc import Mapping
from typing import Any, ClassVar
from urllib.parse import urlparse

from pydantic import ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEFAULT_ENV_FILE = "env/.env"


def resolve_env_file() -> str:
    """Path to the settings env file.

    Matches the Makefile normalisation: a *defined but empty* ``ENV_FILE=`` must
    not disable the file (shell env outranks ``--env-file`` / pydantic sources,
    and blank path loads nothing — then empty ``POSTGRES_HOST``/``PORT`` from the
    process surface as a cryptic ValidationError on alembic/API boot).
    """
    raw = os.getenv("ENV_FILE")
    if raw is None:
        return _DEFAULT_ENV_FILE
    stripped = raw.strip()
    return stripped or _DEFAULT_ENV_FILE


def _without_source_dump(exc: ValidationError) -> ValidationError:
    """Rebuild a config error without pydantic's whole-input ``input`` payload.

    A **field-level** error carries one value the operator typed (``input_value='prodction'``)
    — that is what makes the message useful, and it is not a secret. A **model-level**
    ``ValueError`` (the cross-config gates) carries the entire settings source dict instead:
    every key of the env file and the process env, secrets included, unredacted.
    ``str(exc)`` abbreviates that dict past recognition, but ``exc.errors()`` and
    ``exc.json()`` do not, so one ``logger.error(errors=exc.errors())`` would put
    ``JWT_SECRET``/``POSTGRES_PASSWORD`` into a log. Only container inputs are dropped,
    so a typo keeps its value.
    """
    entries: list[Any] = []
    changed = False
    for entry in exc.errors():
        if isinstance(entry.get("input"), Mapping | list | tuple | set):
            entries.append({key: value for key, value in entry.items() if key != "input"})
            changed = True
        else:
            entries.append(entry)
    if not changed:
        return exc
    return ValidationError.from_exception_data(exc.title, entries)


class BaseConfig(BaseSettings):
    """Базовый класс с конфигурацией для чтения плоского .env файла."""

    model_config: ClassVar[SettingsConfigDict] = SettingsConfigDict(
        env_file=resolve_env_file(),
        env_file_encoding="utf-8",
        # Empty process env (``POSTGRES_HOST=``) must not beat values from the env file.
        env_ignore_empty=True,
        extra="ignore",
        case_sensitive=True,
        env_nested_delimiter="__",
        env_prefix="",
        populate_by_name=True,
        frozen=True,
        validate_default=True,
    )

    def __init__(self, **values: Any) -> None:
        """Validate, then re-raise without the settings dump (see ``_without_source_dump``).

        ``**values`` forwards pydantic-settings' own ``_env_file``/``_secrets_dir``/… knobs
        unchanged; only the raised error is rewritten.
        """
        try:
            super().__init__(**values)
        except ValidationError as exc:
            raise _without_source_dump(exc) from None


def validate_base_url(value: str, provider_name: str) -> str:
    """Проверяет корректность базового URL для провайдера."""
    parsed = urlparse(value)
    if not parsed.scheme or not parsed.netloc:
        raise ValueError(f"Invalid {provider_name} URL: {value}")
    return value
