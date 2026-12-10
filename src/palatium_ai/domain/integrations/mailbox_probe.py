# src/palatium_ai/domain/integrations/mailbox_probe.py

"""Проверка ящика до сохранения: порт «войти и убедиться» (ADR-0043 S4.3).

Форма ящика проверяется чисто (``mailbox.py``), но «поля заполнены правильно» не значит
«ящик работает»: пароль приложения мог быть отозван, сервер закрыт корпоративным
файрволом, порт перепутан. Сохранять такую связь нельзя — витрина показала бы
``connected``, а каждый инструментный вызов падал бы на входе.

Порт намеренно узкий — один метод без подробностей реализации. Домен не знает ни про
``imaplib``, ни про TLS, ни про таймауты; инфраструктура не знает про секрет-стор и
витрину. Единственное, что пересекает границу, — машинный код отказа, по которому API
выбирает HTTP-статус, и он **не содержит** ни логина, ни пароля.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from palatium_ai.domain.integrations.mailbox import MailboxCredentials


#: Закрытый словарь отказов проверки. Код уходит в API, текст ошибки сервера — нет:
#: провайдеры кладут в ответ произвольный текст, иногда с эхом логина.
MAILBOX_PROBE_CODES = frozenset(
    {
        "mailbox_host_not_allowed",  # адрес ведёт в приватную/служебную сеть
        "mailbox_unreachable",  # DNS/соединение не поднялось
        "mailbox_timeout",  # сервер не ответил за отведённое время
        "mailbox_tls_failed",  # сертификат/рукопожатие
        "mailbox_auth_rejected",  # сервер отверг логин или пароль
    }
)


class MailboxVerificationError(RuntimeError):
    """Ящик не подтвердил вход; ``code`` — из ``MAILBOX_PROBE_CODES``."""

    def __init__(self, code: str) -> None:
        if code not in MAILBOX_PROBE_CODES:
            msg = f"unknown mailbox probe code {code!r}"
            raise ValueError(msg)
        super().__init__(code)
        self.code = code


@runtime_checkable
class MailboxProbePort(Protocol):
    """Минимальный контракт проверки: успех — молчание, отказ — исключение."""

    async def verify(self, credentials: MailboxCredentials) -> None:
        """Войти в IMAP и SMTP; при отказе поднять ``MailboxVerificationError``."""
        ...


__all__ = ["MAILBOX_PROBE_CODES", "MailboxProbePort", "MailboxVerificationError"]
