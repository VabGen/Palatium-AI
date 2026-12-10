"""Форма ящика: чистые проверки до любого I/O (ADR-0043 S4.3).

Тест держит два обещания сразу:

* **отказ называет поле, но не значение** — иначе пароль из неудачной формы попадёт в
  ответ API и в лог (проверяется по ``str(exc)`` и по ``repr`` значения);
* **порт и адрес не превращают форму в сканер сети** — разрешены только почтовые порты,
  адрес без схемы/пути/порта, ``localhost`` не проходит.
"""

from __future__ import annotations

import pytest

from palatium_ai.domain.integrations.mailbox import (
    DEFAULT_IMAP_PORT,
    DEFAULT_SMTP_PORT,
    MailboxCredentialError,
    MailboxCredentials,
    credentials_payload,
    validate_mailbox_credentials,
)

_PASSWORD = "app-password-123"


def _valid(**overrides: object) -> MailboxCredentials:
    values: dict[str, object] = {
        "imap_host": "imap.example.com",
        "imap_port": 993,
        "smtp_host": "smtp.example.com",
        "smtp_port": 465,
        "login": "user@example.com",
        "password": _PASSWORD,
    }
    values.update(overrides)
    return validate_mailbox_credentials(**values)


def test_password_is_excluded_from_repr() -> None:
    credentials = _valid()

    assert _PASSWORD not in repr(credentials)
    assert "password=<redacted>" in repr(credentials)


def test_host_is_normalized_and_defaults_fill_the_ports() -> None:
    credentials = _valid(imap_host="  IMAP.Example.COM.  ", imap_port=None, smtp_port=None)

    assert credentials.imap_host == "imap.example.com"
    assert credentials.imap_port == DEFAULT_IMAP_PORT
    assert credentials.smtp_port == DEFAULT_SMTP_PORT


def test_ipv4_literal_is_allowed_but_ipv6_bracket_form_is_not() -> None:
    assert _valid(imap_host="192.0.2.10").imap_host == "192.0.2.10"

    with pytest.raises(MailboxCredentialError) as caught:
        _valid(imap_host="[2001:db8::1]")
    assert caught.value.code == "mailbox_invalid_host"


@pytest.mark.parametrize(
    "host",
    (
        "",
        "   ",
        "imaps://imap.example.com",
        "imap.example.com:993",
        "imap.example.com/path",
        "localhost",
        "imap_example.com",
        "-imap.example.com",
        "imap..example.com",
        "a" * 254,
        None,
        993,
    ),
)
def test_host_must_be_a_bare_dns_name(host: object) -> None:
    with pytest.raises(MailboxCredentialError) as caught:
        _valid(imap_host=host)

    assert caught.value.code == "mailbox_invalid_host"
    assert caught.value.field == "imap_host"


@pytest.mark.parametrize("port", (22, 0, 65536, -1, True, "993", 3.14))
def test_only_mail_ports_are_accepted(port: object) -> None:
    with pytest.raises(MailboxCredentialError) as caught:
        _valid(imap_port=port)

    assert caught.value.code == "mailbox_invalid_port"
    assert caught.value.field == "imap_port"


@pytest.mark.parametrize("login", ("", "  ", "user\r\nX-Injected: 1", "user\x00", None, 42))
def test_login_rejects_control_characters_and_non_strings(login: object) -> None:
    with pytest.raises(MailboxCredentialError) as caught:
        _valid(login=login)

    assert caught.value.code == "mailbox_invalid_login"


@pytest.mark.parametrize("password", ("", None, 123, "pass\nword", "pass\rword", "x" * 1025))
def test_password_rejects_empty_control_characters_and_oversize(password: object) -> None:
    with pytest.raises(MailboxCredentialError) as caught:
        _valid(password=password)

    assert caught.value.code == "mailbox_invalid_password"
    assert caught.value.field == "password"


def test_error_text_never_repeats_the_rejected_value() -> None:
    secret = "Sup3r-Secret\r\nValue"

    with pytest.raises(MailboxCredentialError) as caught:
        _valid(password=secret)

    assert "Sup3r" not in str(caught.value)
    assert secret not in str(caught.value)


def test_payload_keeps_the_shape_the_mail_tool_expects() -> None:
    payload = credentials_payload(_valid(), obtained_at="2026-12-09T10:00:00+00:00")

    assert payload["kind"] == "mailbox"
    assert payload["imap"] == {"host": "imap.example.com", "port": 993}
    assert payload["smtp"] == {"host": "smtp.example.com", "port": 465}
    assert payload["login"] == "user@example.com"
    assert payload["password"] == _PASSWORD
    assert payload["obtained_at"] == "2026-12-09T10:00:00+00:00"
