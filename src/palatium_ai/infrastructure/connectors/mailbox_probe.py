# src/palatium_ai/infrastructure/connectors/mailbox_probe.py

"""Реальная проверка ящика: IMAP LOGIN + SMTP AUTH до сохранения (ADR-0043 S4.3).

Почему вход выполняется здесь, а не в домене: это сеть, а домен обязан оставаться чистым.
Почему обе половины (IMAP и SMTP): инструменту нужны и чтение, и отправка; «половина
ящика» в секрет-сторе — это связь, которая работает через раз.

Безопасность исходящего соединения. Адрес вводит пользователь, а соединение открывает
**сервер** — это классический SSRF. Поэтому перед подключением имя резолвится и все
полученные адреса обязаны быть публичными (``is_global``): приватные, loopback,
link-local и служебные диапазоны отвергаются кодом ``mailbox_host_not_allowed``.
Порты ограничены почтовыми ещё в домене. Это не полная защита от DNS-rebinding (имя
может резолвиться по-разному между проверкой и соединением), но она убирает самый
дешёвый сценарий «форма как сканер внутренней сети».

Логи: только машинный код. ``imaplib``/``smtplib`` в тексте исключения могут вернуть
эхо логина — наружу оно не уходит, пользователь видит фиксированную фразу API.
"""

from __future__ import annotations

import asyncio
import imaplib
import ipaddress
import smtplib
import socket
import ssl

from typing import Final

from palatium_ai.core.logging import get_logger
from palatium_ai.domain.integrations.mailbox import MailboxCredentials
from palatium_ai.domain.integrations.mailbox_probe import MailboxVerificationError

logger = get_logger(__name__)

_DEFAULT_TIMEOUT: Final = 10.0


class MailboxLoginProbe:
    """Проверить ящик входом; блокирующие библиотеки уходят в рабочий поток."""

    def __init__(self, *, timeout_seconds: float = _DEFAULT_TIMEOUT) -> None:
        self._timeout = timeout_seconds

    async def verify(self, credentials: MailboxCredentials) -> None:
        await self._require_public(credentials.imap_host, credentials.imap_port)
        if credentials.smtp_host != credentials.imap_host or credentials.smtp_port != credentials.imap_port:
            await self._require_public(credentials.smtp_host, credentials.smtp_port)
        await asyncio.to_thread(self._verify_imap, credentials)
        await asyncio.to_thread(self._verify_smtp, credentials)

    async def _require_public(self, host: str, port: int) -> None:
        """Резолв + проверка каждого адреса: соединение идёт только в публичную сеть."""
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(
                host,
                port,
                type=socket.SOCK_STREAM,
            )
        except socket.gaierror, UnicodeError:
            raise MailboxVerificationError("mailbox_unreachable") from None
        if not infos:
            raise MailboxVerificationError("mailbox_unreachable")
        for info in infos:
            address = info[4][0]
            try:
                parsed = ipaddress.ip_address(str(address).split("%", 1)[0])
            except ValueError:
                raise MailboxVerificationError("mailbox_unreachable") from None
            if not parsed.is_global:
                logger.warning("connectors.mailbox.host_not_allowed")
                raise MailboxVerificationError("mailbox_host_not_allowed")

    def _verify_imap(self, credentials: MailboxCredentials) -> None:
        client: imaplib.IMAP4 | None = None
        try:
            client = self._open_imap(credentials)
            client.login(credentials.login, credentials.password)
        except imaplib.IMAP4.error:
            raise MailboxVerificationError("mailbox_auth_rejected") from None
        except ssl.SSLError:
            raise MailboxVerificationError("mailbox_tls_failed") from None
        except TimeoutError:
            raise MailboxVerificationError("mailbox_timeout") from None
        except OSError:
            raise MailboxVerificationError("mailbox_unreachable") from None
        finally:
            _quiet_logout(client)

    def _open_imap(self, credentials: MailboxCredentials) -> imaplib.IMAP4:
        # 143 — открытый IMAP: без STARTTLS логин ушёл бы открытым текстом, поэтому
        # соединение без шифрования не принимается вовсе.
        if credentials.imap_port == 143:
            client = imaplib.IMAP4(credentials.imap_host, credentials.imap_port, timeout=self._timeout)
            try:
                client.starttls()
            except imaplib.IMAP4.error, ssl.SSLError, OSError:
                _quiet_logout(client)
                raise MailboxVerificationError("mailbox_tls_failed") from None
            return client
        return imaplib.IMAP4_SSL(credentials.imap_host, credentials.imap_port, timeout=self._timeout)

    def _verify_smtp(self, credentials: MailboxCredentials) -> None:
        client: smtplib.SMTP | None = None
        try:
            client = self._open_smtp(credentials)
            client.login(credentials.login, credentials.password)
        except smtplib.SMTPAuthenticationError:
            raise MailboxVerificationError("mailbox_auth_rejected") from None
        except smtplib.SMTPNotSupportedError:
            # Сервер без AUTH: вход не проверить, значит и сохранение не подтверждено.
            raise MailboxVerificationError("mailbox_auth_rejected") from None
        except smtplib.SMTPException:
            raise MailboxVerificationError("mailbox_unreachable") from None
        except ssl.SSLError:
            raise MailboxVerificationError("mailbox_tls_failed") from None
        except TimeoutError:
            raise MailboxVerificationError("mailbox_timeout") from None
        except OSError:
            raise MailboxVerificationError("mailbox_unreachable") from None
        finally:
            _quiet_smtp_quit(client)

    def _open_smtp(self, credentials: MailboxCredentials) -> smtplib.SMTP:
        if credentials.smtp_port == 465:
            return smtplib.SMTP_SSL(credentials.smtp_host, credentials.smtp_port, timeout=self._timeout)
        client = smtplib.SMTP(credentials.smtp_host, credentials.smtp_port, timeout=self._timeout)
        client.starttls(context=ssl.create_default_context())
        return client


def _quiet_logout(client: imaplib.IMAP4 | None) -> None:
    """Закрыть соединение, не заслоняя настоящую ошибку отказом ``logout``."""
    if client is None:
        return
    try:
        client.logout()
    except Exception:  # noqa: BLE001 - закрытие best effort, ошибка уже выбрана
        return


def _quiet_smtp_quit(client: smtplib.SMTP | None) -> None:
    if client is None:
        return
    try:
        client.quit()
    except Exception:  # noqa: BLE001 - закрытие best effort, ошибка уже выбрана
        return


__all__ = ["MailboxLoginProbe"]
