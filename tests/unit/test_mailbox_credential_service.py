"""Сервис формы ящика: проверка → шифрование → связь, изоляция A/B (ADR-0043 S4.3).

Ключевые обещания, и каждое проверяется здесь фактом, а не комментарием:

* пароль не лежит в секрет-сторе открытым текстом и не попадает в ``repr``/лог;
* ``(user_id, secret_ref)`` — ключ хранилища: A и B с одним и тем же коннектором не
  перетирают и не читают секреты друг друга (запись/удаление A не трогает B);
* отказ пробника или формы не оставляет **ни** секрета, **ни** строки связи;
* отказ записи связи удаляет уже записанный секрет (компенсация), а не оставляет
  шифротекст без адреса.
"""

from __future__ import annotations

import pytest

from sqlalchemy.exc import SQLAlchemyError
from structlog.testing import capture_logs

from palatium_ai.application.services.connector_oauth_service import (
    ConnectorNotConfiguredError,
    ConnectorNotFoundError,
    ConnectorNotReadyError,
)
from palatium_ai.application.services.mailbox_credential_service import (
    MailboxCredentialInvalidError,
    MailboxCredentialService,
    MailboxProbeFailedError,
)
from palatium_ai.core.security.connector_secret_box import ConnectorSecretBox, ConnectorSecretError, secret_aad
from palatium_ai.domain.integrations.connection import PluginConnection, secret_ref_for
from palatium_ai.domain.integrations.mailbox import MailboxCredentials
from palatium_ai.domain.integrations.mailbox_probe import MailboxVerificationError

_KEY = "test-connectors-secret-key-0123456789"
_PASSWORD = "app-password-123"
_LOGIN = "user@example.com"


class _SecretStore:
    """Секрет-стор с ключом ``(user_id, secret_ref)`` — как таблица под RLS."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], str] = {}

    async def put_secret(self, *, user_id: str, secret_ref: str, sealed: str) -> None:
        self.rows[(user_id, secret_ref)] = sealed

    async def get_secret(self, *, user_id: str, secret_ref: str) -> str | None:
        return self.rows.get((user_id, secret_ref))

    async def delete_secret(self, *, user_id: str, secret_ref: str) -> bool:
        return self.rows.pop((user_id, secret_ref), None) is not None


class _ConnectionStore:
    def __init__(self, *, fail: bool = False) -> None:
        self.rows: dict[tuple[str, str], PluginConnection] = {}
        self.fail = fail

    async def list_connections(self, *, user_id: str) -> tuple[PluginConnection, ...]:
        return tuple(row for (uid, _), row in self.rows.items() if uid == user_id)

    async def upsert_connection(self, *, user_id: str, org_id: str, connection: PluginConnection) -> None:
        _ = org_id
        if self.fail:
            raise SQLAlchemyError("write failed")
        self.rows[(user_id, connection.plugin_id)] = connection

    async def mark_expired(self, *, user_id: str, plugin_id: str, reason: str) -> bool:
        _ = user_id, plugin_id, reason
        raise AssertionError("not used by the mailbox service")

    async def delete_connection(self, *, user_id: str, plugin_id: str) -> bool:
        return self.rows.pop((user_id, plugin_id), None) is not None


class _Probe:
    def __init__(self, *, fail: str | None = None) -> None:
        self.calls: list[MailboxCredentials] = []
        self._fail = fail

    async def verify(self, credentials: MailboxCredentials) -> None:
        self.calls.append(credentials)
        if self._fail is not None:
            raise MailboxVerificationError(self._fail)


def _service(
    *,
    probe: _Probe | None = None,
    secrets: _SecretStore | None = None,
    connections: _ConnectionStore | None = None,
    box: ConnectorSecretBox | None = None,
) -> tuple[MailboxCredentialService, _Probe, _SecretStore, _ConnectionStore]:
    resolved_probe = probe or _Probe()
    resolved_secrets = secrets or _SecretStore()
    resolved_connections = connections or _ConnectionStore()
    service = MailboxCredentialService(
        connections=resolved_connections,
        secrets=resolved_secrets,
        probe=resolved_probe,
        box=box or ConnectorSecretBox(_KEY),
    )
    return service, resolved_probe, resolved_secrets, resolved_connections


async def _connect(service: MailboxCredentialService, *, user_id: str = "user-a", plugin_id: str = "email") -> str:
    result = await service.connect(
        plugin_id=plugin_id,
        user_id=user_id,
        org_id="org-1",
        imap_host="imap.example.com",
        imap_port=993,
        smtp_host="smtp.example.com",
        smtp_port=465,
        login=_LOGIN,
        password=_PASSWORD,
    )
    return result.account_label


@pytest.mark.asyncio()
async def test_connect_seals_the_password_and_records_the_connection() -> None:
    service, probe, secrets, connections = _service()

    label = await _connect(service)

    assert label == _LOGIN
    assert len(probe.calls) == 1
    sealed = secrets.rows[("user-a", secret_ref_for("email"))]
    assert _PASSWORD not in sealed
    opened = ConnectorSecretBox(_KEY).open(sealed, aad=secret_aad(user_id="user-a", plugin_id="email"))
    assert b'"password":"app-password-123"' in opened
    connection = connections.rows[("user-a", "email")]
    assert connection.status == "connected"
    assert connection.account_label == _LOGIN
    assert connection.secret_ref == secret_ref_for("email")
    assert connection.scopes == ("IMAP", "SMTP")


@pytest.mark.asyncio()
async def test_users_a_and_b_keep_separate_secrets_for_the_same_connector() -> None:
    service, _, secrets, _ = _service()

    await _connect(service, user_id="user-a")
    await _connect(service, user_id="user-b")

    ref = secret_ref_for("email")
    assert set(secrets.rows) == {("user-a", ref), ("user-b", ref)}
    assert secrets.rows[("user-a", ref)] != secrets.rows[("user-b", ref)]
    # Секрет B не открывается ключом A: AAD привязан к владельцу.
    with pytest.raises(ConnectorSecretError):
        ConnectorSecretBox(_KEY).open(
            secrets.rows[("user-b", ref)],
            aad=secret_aad(user_id="user-a", plugin_id="email"),
        )


@pytest.mark.asyncio()
async def test_disconnecting_one_user_does_not_touch_the_other() -> None:
    service, _, secrets, connections = _service()
    await _connect(service, user_id="user-a")
    await _connect(service, user_id="user-b")

    removed = await service.disconnect(plugin_id="email", user_id="user-a")

    assert removed is True
    ref = secret_ref_for("email")
    assert ("user-a", ref) not in secrets.rows
    assert ("user-b", ref) in secrets.rows
    assert ("user-b", "email") in connections.rows


@pytest.mark.asyncio()
async def test_a_rejected_probe_leaves_nothing_behind() -> None:
    service, probe, secrets, connections = _service(probe=_Probe(fail="mailbox_auth_rejected"))

    with pytest.raises(MailboxProbeFailedError) as caught:
        await _connect(service)

    assert caught.value.code == "mailbox_auth_rejected"
    assert secrets.rows == {}
    assert connections.rows == {}
    assert len(probe.calls) == 1


@pytest.mark.asyncio()
async def test_an_invalid_form_never_reaches_the_probe() -> None:
    service, probe, secrets, connections = _service()

    with pytest.raises(MailboxCredentialInvalidError) as caught:
        await service.connect(
            plugin_id="email",
            user_id="user-a",
            org_id="org-1",
            imap_host="imaps://imap.example.com",
            imap_port=993,
            smtp_host="smtp.example.com",
            smtp_port=465,
            login=_LOGIN,
            password=_PASSWORD,
        )

    assert caught.value.code == "mailbox_invalid_host"
    assert probe.calls == []
    assert secrets.rows == {}
    assert connections.rows == {}


@pytest.mark.asyncio()
async def test_an_oauth_connector_rejects_the_mailbox_form() -> None:
    service, probe, _, _ = _service()

    with pytest.raises(ConnectorNotConfiguredError):
        await _connect(service, plugin_id="gmail")
    assert probe.calls == []


@pytest.mark.asyncio()
async def test_an_unknown_connector_is_not_found() -> None:
    service, _, _, _ = _service()

    with pytest.raises(ConnectorNotFoundError):
        await _connect(service, plugin_id="nope")


@pytest.mark.asyncio()
async def test_without_the_encryption_key_the_form_is_refused() -> None:
    probe = _Probe()
    service = MailboxCredentialService(
        connections=_ConnectionStore(),
        secrets=_SecretStore(),
        probe=probe,
        box=None,
    )

    with pytest.raises(ConnectorNotReadyError):
        await _connect(service)
    assert probe.calls == []


@pytest.mark.asyncio()
async def test_logs_never_contain_the_password_or_the_login() -> None:
    service, _, _, _ = _service()

    with capture_logs() as logs:
        await _connect(service)

    rendered = repr(logs)
    assert _PASSWORD not in rendered
    assert _LOGIN not in rendered


@pytest.mark.asyncio()
async def test_a_failed_connection_write_removes_the_sealed_secret() -> None:
    service, _, secrets, connections = _service(connections=_ConnectionStore(fail=True))

    with pytest.raises(SQLAlchemyError):
        await _connect(service)

    assert connections.rows == {}
    assert secrets.rows == {}
