"""Пробник ящика: форма не превращается в сканер сети (ADR-0043 S4.3).

Полный вход в IMAP/SMTP в unit-прогоне не проверяется — это внешняя сеть (live-тест).
Проверяется то, что решается **до** соединения и потому детерминировано: адрес из формы
резолвится, и каждый полученный адрес обязан быть публичным. ``127.0.0.1`` и
``10.0.0.1`` отсекаются без единого пакета наружу.
"""

from __future__ import annotations

import pytest

from palatium_ai.domain.integrations.mailbox import MailboxCredentials
from palatium_ai.domain.integrations.mailbox_probe import MailboxVerificationError
from palatium_ai.infrastructure.connectors.mailbox_probe import MailboxLoginProbe


def _credentials(*, host: str) -> MailboxCredentials:
    return MailboxCredentials(
        imap_host=host,
        imap_port=993,
        smtp_host=host,
        smtp_port=465,
        login="user@example.com",
        password="app-password-123",
    )


@pytest.mark.asyncio()
@pytest.mark.parametrize("host", ("127.0.0.1", "10.0.0.1", "192.168.1.10", "::1"))
async def test_private_addresses_are_refused_before_any_connection(host: str) -> None:
    with pytest.raises(MailboxVerificationError) as caught:
        await MailboxLoginProbe().verify(_credentials(host=host))

    assert caught.value.code == "mailbox_host_not_allowed"


def test_only_known_probe_codes_are_constructible() -> None:
    with pytest.raises(ValueError):
        MailboxVerificationError("something_the_api_does_not_know")
