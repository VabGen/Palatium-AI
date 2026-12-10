# src/palatium_ai/application/services/mailbox_credential_service.py

"""Сохранение и удаление учётных данных ящика IMAP/SMTP (ADR-0043 S4.3).

Порядок — часть контракта, и он тот же, что у OAuth-входа:

1. строка каталога проверяется **до** любой записи: у ``gmail`` нет формы ящика, и
   попытка прислать пароль туда — отказ, а не «сохраню, вдруг пригодится»;
2. форма проверяется доменом (``mailbox.py``) — ошибка называет поле, не значение;
3. ящик проверяется живым входом (``MailboxProbePort``) **до** шифрования и записи;
4. пароль шифруется (AES-GCM, AAD = ``user_id:plugin_id``) и только потом попадает в
   секрет-стор; строка связи пишется последней, чтобы витрина не увидела ``connected``
   без секрета;
5. при отказе записи связи секрет удаляется компенсацией — «мёртвый» шифротекст без
   адреса не остаётся.

Сервис не логирует ни логин, ни пароль, ни адрес сервера: только plugin id и машинный
код отказа. Пароль не покидает этот класс и секрет-стор.
"""

from __future__ import annotations

import json

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import structlog

from sqlalchemy.exc import SQLAlchemyError

from palatium_ai.application.services.connector_oauth_service import (
    ConnectorNotConfiguredError,
    ConnectorNotFoundError,
    ConnectorNotReadyError,
)
from palatium_ai.core.security.connector_secret_box import ConnectorSecretBox, secret_aad
from palatium_ai.domain.integrations.catalog import PluginSpec, plugin_spec
from palatium_ai.domain.integrations.connection import PluginConnection, secret_ref_for
from palatium_ai.domain.integrations.mailbox import (
    MailboxCredentialError,
    MailboxCredentials,
    credentials_payload,
    validate_mailbox_credentials,
)
from palatium_ai.domain.integrations.mailbox_probe import MailboxVerificationError

if TYPE_CHECKING:
    from collections.abc import Callable

    from palatium_ai.core.config.connectors import ConnectorsConfig
    from palatium_ai.domain.integrations.connection import (
        ConnectorSecretStorePort,
        PluginConnectionStorePort,
    )
    from palatium_ai.domain.integrations.mailbox_probe import MailboxProbePort

logger = structlog.get_logger(__name__)


class MailboxCredentialInvalidError(RuntimeError):
    """Форма ящика не прошла проверку; ``code``/``field`` — машинные, без значений."""

    def __init__(self, *, code: str, field: str) -> None:
        super().__init__(f"mailbox field {field!r} is invalid ({code})")
        self.code = code
        self.field = field


class MailboxProbeFailedError(RuntimeError):
    """Живой вход не подтвердил ящик. Код — из ``MAILBOX_PROBE_CODES``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class MailboxConnectResult:
    """Связь сохранена: что подключили и под какой подписью витрина её покажет."""

    plugin_id: str
    account_label: str


def build_mailbox_credential_service(
    settings: ConnectorsConfig,
    *,
    connections: PluginConnectionStorePort,
    secrets: ConnectorSecretStorePort,
    probe: MailboxProbePort,
) -> MailboxCredentialService:
    """Собрать сервис; отсутствие ``CONNECTORS_SECRET_KEY`` — законное состояние."""
    key_material = settings.secret_key_value()
    box = None if key_material is None else ConnectorSecretBox(key_material)
    return MailboxCredentialService(connections=connections, secrets=secrets, probe=probe, box=box)


class MailboxCredentialService:
    """Форма ящика: проверка → шифрование → секрет-стор → строка связи."""

    def __init__(
        self,
        *,
        connections: PluginConnectionStorePort,
        secrets: ConnectorSecretStorePort,
        probe: MailboxProbePort,
        box: ConnectorSecretBox | None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._connections = connections
        self._secrets = secrets
        self._probe = probe
        self._box = box
        self._now = now or (lambda: datetime.now(UTC))

    async def connect(
        self,
        *,
        plugin_id: str,
        user_id: str,
        org_id: str,
        imap_host: object,
        imap_port: object,
        smtp_host: object,
        smtp_port: object,
        login: object,
        password: object,
    ) -> MailboxConnectResult:
        """Проверить ящик и сохранить связь; отказ не оставляет ни секрета, ни строки."""
        spec = self._account_form_spec(plugin_id)
        uid = _require(user_id, name="user_id")
        try:
            credentials = validate_mailbox_credentials(
                imap_host=imap_host,
                imap_port=imap_port,
                smtp_host=smtp_host,
                smtp_port=smtp_port,
                login=login,
                password=password,
            )
        except MailboxCredentialError as exc:
            raise MailboxCredentialInvalidError(code=exc.code, field=exc.field) from None

        box = self._require_box()
        try:
            await self._probe.verify(credentials)
        except MailboxVerificationError as exc:
            logger.info("connectors.mailbox.probe_rejected", plugin_id=spec.id, reason=exc.code)
            raise MailboxProbeFailedError(exc.code) from None

        secret_ref = secret_ref_for(spec.id)
        sealed = box.seal(
            _encode_payload(credentials, now=self._now()),
            aad=secret_aad(user_id=uid, plugin_id=spec.id),
        )
        await self._secrets.put_secret(user_id=uid, secret_ref=secret_ref, sealed=sealed)
        connection = PluginConnection(
            plugin_id=spec.id,
            status="connected",
            connected_at=self._now(),
            expires_at=None,
            scopes=spec.scopes,
            secret_ref=secret_ref,
            account_label=credentials.login,
        )
        try:
            await self._connections.upsert_connection(
                user_id=uid,
                org_id=(org_id or "").strip() or uid,
                connection=connection,
            )
        except SQLAlchemyError:
            # Секрет уже записан, строки связи нет: без компенсации остался бы «мёртвый»
            # шифротекст без адреса. Повторный вход перезапишет его, но чистить честнее.
            await self._secrets.delete_secret(user_id=uid, secret_ref=secret_ref)
            raise
        logger.info("connectors.mailbox.connected", plugin_id=spec.id, has_account_label=True)
        return MailboxConnectResult(plugin_id=spec.id, account_label=credentials.login)

    async def disconnect(self, *, plugin_id: str, user_id: str) -> bool:
        """Удалить связь и шифротекст. Повтор идемпотентен, как у OAuth-отключения."""
        spec = self._account_form_spec(plugin_id)
        uid = _require(user_id, name="user_id")
        removed = await self._connections.delete_connection(user_id=uid, plugin_id=spec.id)
        await self._secrets.delete_secret(user_id=uid, secret_ref=secret_ref_for(spec.id))
        logger.info("connectors.mailbox.disconnected", plugin_id=spec.id, removed=removed)
        return removed

    # ── helpers ─────────────────────────────────────────────────────────────

    @staticmethod
    def _account_form_spec(plugin_id: str) -> PluginSpec:
        spec = plugin_spec(plugin_id)
        if spec is None:
            raise ConnectorNotFoundError("unknown connector id")
        if spec.kind != "connector" or spec.credential_mode != "account_form":
            # OAuth-коннектор не принимает пароль ящика: у него другой способ входа.
            raise ConnectorNotConfiguredError("connector does not use an account form")
        return spec

    def _require_box(self) -> ConnectorSecretBox:
        if self._box is None:
            raise ConnectorNotReadyError("CONNECTORS_SECRET_KEY is not configured")
        return self._box


def _encode_payload(credentials: MailboxCredentials, *, now: datetime) -> bytes:
    return json.dumps(
        credentials_payload(credentials, obtained_at=now.isoformat()),
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _require(value: str, *, name: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise ValueError(f"{name} must not be empty")
    return cleaned


__all__ = [
    "MailboxConnectResult",
    "MailboxCredentialInvalidError",
    "MailboxCredentialService",
    "MailboxProbeFailedError",
    "build_mailbox_credential_service",
]
