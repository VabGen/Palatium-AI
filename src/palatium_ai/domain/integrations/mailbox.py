# src/palatium_ai/domain/integrations/mailbox.py

"""Учётные данные ящика IMAP/SMTP: проверка формы до сохранения (ADR-0043 S4.3).

Ящик — единственный коннектор, данные которого вводит сам пользователь: OAuth-клиента
администратора там нет (``admin_configured=None`` в каталоге). Поэтому входящее значение
проходит **два** разных барьера, и этот модуль — первый, чистый:

1. **форма** (здесь) — адрес сервера действительно адрес, порт в допустимом диапазоне,
   логин и пароль непустые и без управляющих символов. Ошибка называет *поле* и машинный
   код, но никогда — значение: пароль не должен попасть ни в ответ API, ни в лог, даже
   когда он «неправильный».
2. **живой вход** (``MailboxProbePort``) — IMAP LOGIN и SMTP AUTH перед сохранением.
   Это уже I/O, поэтому порт; домен о нём знает только контракт.

Почему порт, а не сохранение «как есть»: недоступный или отвергнутый ящик, записанный в
секрет-стор, выглядит для витрины как рабочая связь, а каждый вызов инструмента потом
падает. Проверка *до* записи — единственное место, где отказ ещё можно объяснить словами.

Почему диапазон портов узкий: сервер инициирует исходящее соединение по адресу, который
ввёл пользователь. Произвольный порт превращает форму в сканер сети (SSRF). Разрешены
только порты почтовых протоколов; адрес дополнительно проверяется на «публичность»
резолвером в инфраструктурном пробнике.
"""

from __future__ import annotations

import ipaddress
import re

from dataclasses import dataclass
from typing import Final

#: Порты, которые действительно говорят на IMAP/SMTP (TLS и STARTTLS).
ALLOWED_MAIL_PORTS: Final[frozenset[int]] = frozenset({993, 143, 465, 587})

DEFAULT_IMAP_PORT: Final = 993
DEFAULT_SMTP_PORT: Final = 465

_MAX_HOST_LENGTH: Final = 253
_MAX_LOGIN_LENGTH: Final = 320
_MAX_PASSWORD_LENGTH: Final = 1024

_LABEL_RE: Final = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_FORBIDDEN_IN_VALUE: Final = frozenset("\x00\r\n\t")


class MailboxCredentialError(ValueError):
    """Данные ящика не годятся для сохранения.

    ``code`` — машинный код для API; ``field`` — имя поля формы. Значение поля в
    сообщение не включается: исключение может попасть в лог, а в поле лежит пароль.
    """

    def __init__(self, code: str, field: str) -> None:
        super().__init__(f"mailbox field {field!r} is invalid ({code})")
        self.code = code
        self.field = field


@dataclass(frozen=True, slots=True)
class MailboxCredentials:
    """Проверенные данные ящика. Пароль исключён из ``repr``.

    ``repr=False`` у пароля — не украшение: ``MailboxCredentials`` попадает в
    ``except``-логи и в тестовые диффы, а ``dataclass`` по умолчанию печатает все поля.
    """

    imap_host: str
    imap_port: int
    smtp_host: str
    smtp_port: int
    login: str
    password: str

    def __repr__(self) -> str:
        """Печать без пароля: объект попадает в логи отказов и в диффы тестов."""
        return (
            f"MailboxCredentials(imap_host={self.imap_host!r}, imap_port={self.imap_port}, "
            f"smtp_host={self.smtp_host!r}, smtp_port={self.smtp_port}, "
            f"login={self.login!r}, password=<redacted>)"
        )


def validate_mailbox_credentials(
    *,
    imap_host: object,
    imap_port: object,
    smtp_host: object,
    smtp_port: object,
    login: object,
    password: object,
) -> MailboxCredentials:
    """Проверить и нормализовать форму ящика; вернуть неизменяемое значение.

    Типы ``object``, а не ``str``: вход приходит из JSON, и ``null``/число в поле
    логина — такой же отказ формы, а не 500. Ни одно сообщение не повторяет значение.
    """
    normalized_imap = _host(imap_host, field="imap_host")
    normalized_smtp = _host(smtp_host, field="smtp_host")
    return MailboxCredentials(
        imap_host=normalized_imap,
        imap_port=_port(imap_port, field="imap_port", default=DEFAULT_IMAP_PORT),
        smtp_host=normalized_smtp,
        smtp_port=_port(smtp_port, field="smtp_port", default=DEFAULT_SMTP_PORT),
        login=_login(login),
        password=_password(password),
    )


def _host(value: object, *, field: str) -> str:
    """Хост без схемы, пути и порта: ``imap.example.com``, а не ``imaps://…:993``."""
    if not isinstance(value, str):
        raise MailboxCredentialError("mailbox_invalid_host", field)
    host = value.strip().lower().rstrip(".")
    if not host or len(host) > _MAX_HOST_LENGTH:
        raise MailboxCredentialError("mailbox_invalid_host", field)
    if _contains_forbidden(host) or "/" in host or ":" in host or "://" in host:
        raise MailboxCredentialError("mailbox_invalid_host", field)
    try:
        ipaddress.ip_address(host)
    except ValueError:
        labels = host.split(".")
        if len(labels) < 2 or any(not _LABEL_RE.match(label) for label in labels):
            raise MailboxCredentialError("mailbox_invalid_host", field) from None
    return host


def _port(value: object, *, field: str, default: int) -> int:
    """Порт из закрытого набора почтовых протоколов; пусто — порт по умолчанию."""
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise MailboxCredentialError("mailbox_invalid_port", field)
    if value not in ALLOWED_MAIL_PORTS:
        raise MailboxCredentialError("mailbox_invalid_port", field)
    return value


def _login(value: object) -> str:
    if not isinstance(value, str):
        raise MailboxCredentialError("mailbox_invalid_login", "login")
    login = value.strip()
    if not login or len(login) > _MAX_LOGIN_LENGTH or _contains_forbidden(login):
        raise MailboxCredentialError("mailbox_invalid_login", "login")
    return login


def _password(value: object) -> str:
    """Пароль не нормализуется: пробелы по краям могут быть частью пароля.

    Отклоняются только пустое значение, сверхдлина и управляющие символы: перевод
    строки в поле пароля — признак того, что в форму вставили не то.
    """
    if not isinstance(value, str):
        raise MailboxCredentialError("mailbox_invalid_password", "password")
    if not value or len(value) > _MAX_PASSWORD_LENGTH or _contains_forbidden(value):
        raise MailboxCredentialError("mailbox_invalid_password", "password")
    return value


def _contains_forbidden(value: str) -> bool:
    return any(char in _FORBIDDEN_IN_VALUE or ord(char) < 0x20 or ord(char) == 0x7F for char in value)


def credentials_payload(credentials: MailboxCredentials, *, obtained_at: str) -> dict[str, object]:
    """Тело секрета: ровно то, что нужно инструменту, без служебных полей связи.

    Отдельная функция — чтобы формат шифротекста не собирался в двух местах (сервис
    сохранения и будущий SMTP/IMAP-клиент). ``obtained_at`` — ISO-время, по нему
    карточка может показать, когда ящик проверен.
    """
    return {
        "kind": "mailbox",
        "imap": {"host": credentials.imap_host, "port": credentials.imap_port},
        "smtp": {"host": credentials.smtp_host, "port": credentials.smtp_port},
        "login": credentials.login,
        "password": credentials.password,
        "obtained_at": obtained_at,
    }


__all__ = [
    "ALLOWED_MAIL_PORTS",
    "DEFAULT_IMAP_PORT",
    "DEFAULT_SMTP_PORT",
    "MailboxCredentialError",
    "MailboxCredentials",
    "credentials_payload",
    "validate_mailbox_credentials",
]
