# tests/unit/test_connector_secret_box.py

"""Шифрование пользовательских токенов коннекторов (ADR-0043 S4.1).

Токен почты — ключ от чужого ящика. Тесты держат три свойства, без которых хранилище
секретов становится хуже открытого текста:

* AAD привязывает шифротекст к ``user_id:plugin_id`` — подмена строки между
  пользователями падает, а не отдаёт чужой токен;
* GCM ловит любое изменение байтов — восстановление «наполовину» невозможно;
* формат версионирован: будущая смена ключа не должна молча читаться старым кодом.
"""

from __future__ import annotations

import pytest

from palatium_ai.core.security.connector_secret_box import (
    ConnectorSecretBox,
    ConnectorSecretError,
    derive_key,
    secret_aad,
)

_KEY = "test-connectors-key-material-0123456789"
_AAD = "user-1:gmail"
_PLAINTEXT = b'{"access_token":"ya29.secret","refresh_token":"1//refresh"}'


def _box(material: str = _KEY) -> ConnectorSecretBox:
    return ConnectorSecretBox(material)


def test_round_trip_returns_the_exact_payload() -> None:
    box = _box()

    sealed = box.seal(_PLAINTEXT, aad=_AAD)

    assert box.open(sealed, aad=_AAD) == _PLAINTEXT


def test_sealed_value_has_versioned_format_and_no_plaintext() -> None:
    sealed = _box().seal(_PLAINTEXT, aad=_AAD)

    parts = sealed.split(".")
    assert len(parts) == 3
    assert parts[0] == "v1"
    assert "ya29.secret" not in sealed
    assert "refresh" not in sealed


def test_nonce_is_fresh_per_call_so_equal_payloads_differ() -> None:
    """Детерминированный nonce дал бы одинаковый шифротекст двум пользователям."""
    box = _box()

    first = box.seal(_PLAINTEXT, aad=_AAD)
    second = box.seal(_PLAINTEXT, aad=_AAD)

    assert first != second
    assert box.open(first, aad=_AAD) == box.open(second, aad=_AAD)


def test_a_secret_does_not_open_under_another_user() -> None:
    """Подмена строки секрета между пользователями — отказ, а не чужой токен."""
    sealed = _box().seal(_PLAINTEXT, aad=secret_aad(user_id="user-1", plugin_id="gmail"))

    with pytest.raises(ConnectorSecretError):
        _box().open(sealed, aad=secret_aad(user_id="user-2", plugin_id="gmail"))


def test_a_secret_does_not_open_under_another_plugin() -> None:
    sealed = _box().seal(_PLAINTEXT, aad=secret_aad(user_id="user-1", plugin_id="gmail"))

    with pytest.raises(ConnectorSecretError):
        _box().open(sealed, aad=secret_aad(user_id="user-1", plugin_id="drive"))


def test_another_key_cannot_read_the_secret() -> None:
    """Ротация ключа без перезаписи секретов обязана падать, а не возвращать мусор."""
    sealed = _box().seal(_PLAINTEXT, aad=_AAD)

    with pytest.raises(ConnectorSecretError):
        ConnectorSecretBox("another-key-material-9876543210").open(sealed, aad=_AAD)


def test_tampered_ciphertext_is_rejected() -> None:
    sealed = _box().seal(_PLAINTEXT, aad=_AAD)
    version, nonce, payload = sealed.split(".")
    flipped = payload[:4] + ("A" if payload[4] != "A" else "B") + payload[5:]

    with pytest.raises(ConnectorSecretError):
        _box().open(f"{version}.{nonce}.{flipped}", aad=_AAD)


def test_unknown_version_is_rejected() -> None:
    _version, nonce, payload = _box().seal(_PLAINTEXT, aad=_AAD).split(".")

    with pytest.raises(ConnectorSecretError, match="unsupported format"):
        _box().open(f"v2.{nonce}.{payload}", aad=_AAD)


@pytest.mark.parametrize("broken", ("", "not-a-token", "v1.only-two", "v1.foo.bar.baz"))
def test_malformed_values_raise_the_domain_error(broken: str) -> None:
    with pytest.raises(ConnectorSecretError):
        _box().open(broken, aad=_AAD)


def test_wrong_nonce_length_is_rejected() -> None:
    """Nonce фиксированной длины — часть контракта AES-GCM, не «сколько пришло»."""
    _, _, payload = _box().seal(_PLAINTEXT, aad=_AAD).split(".")

    with pytest.raises(ConnectorSecretError, match="invalid nonce"):
        _box().open(f"v1.c2hvcnQ.{payload}", aad=_AAD)


def test_oversized_value_is_rejected_before_decoding() -> None:
    with pytest.raises(ConnectorSecretError, match="too large"):
        _box().open("v1." + "A" * (64 * 1024 + 1), aad=_AAD)


def test_empty_aad_is_a_programming_error_not_a_secret_error() -> None:
    """Пустой AAD снял бы привязку к пользователю — это баг вызывающего кода."""
    box = _box()

    with pytest.raises(ValueError):
        box.seal(_PLAINTEXT, aad="  ")
    with pytest.raises(ValueError):
        box.open(_box().seal(_PLAINTEXT, aad=_AAD), aad="")


def test_key_material_minimum_length_is_enforced() -> None:
    """Ключ из трёх букв выглядит настроенным, но не защищает ничего."""
    with pytest.raises(ValueError, match="at least 16"):
        derive_key("short")
    with pytest.raises(ValueError, match="at least 16"):
        ConnectorSecretBox("   ")


def test_key_derivation_is_stable_and_ignores_padding_whitespace() -> None:
    assert derive_key(_KEY) == derive_key(f"  {_KEY}  ")
    assert len(derive_key(_KEY)) == 32
    assert derive_key(_KEY) != derive_key(_KEY + "x")


def test_aad_names_the_owner_and_plugin() -> None:
    assert secret_aad(user_id="user-1", plugin_id="gmail") == "user-1:gmail"


@pytest.mark.parametrize("user_id, plugin_id", (("", "gmail"), ("user-1", "  ")))
def test_aad_requires_both_parts(user_id: str, plugin_id: str) -> None:
    with pytest.raises(ValueError):
        secret_aad(user_id=user_id, plugin_id=plugin_id)


def test_binary_payload_survives_round_trip() -> None:
    """Внутри — JSON, но гарантию даём для байтов: utf-8 не единственный вход."""
    payload = bytes(range(256))

    assert _box().open(_box().seal(payload, aad=_AAD), aad=_AAD) == payload


def test_empty_payload_round_trips() -> None:
    sealed = _box().seal(b"", aad=_AAD)

    assert _box().open(sealed, aad=_AAD) == b""
