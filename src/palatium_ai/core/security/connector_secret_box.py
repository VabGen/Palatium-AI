# src/palatium_ai/core/security/connector_secret_box.py

"""Шифрование пользовательских токенов коннекторов (ADR-0043 S4.1).

Токен доступа к почте — это ключ от чужого ящика. Он не может лежать в
``plugin_connections`` (эту таблицу читает витрина), не может быть в env (это не настройка
администратора) и не может быть открытым текстом в отдельной таблице (дамп базы = доступ
к ящику). Поэтому строка связи хранит только ``secret_ref``, а сам токен — здесь:
AES-256-GCM, ключ выводится из ``CONNECTORS_SECRET_KEY`` через HKDF-SHA256.

``aad`` (associated data) — ``"{user_id}:{plugin_id}"``. Это связывает шифротекст с
владельцем: если строку секрета подменить между пользователями (баг репозитория, обход RLS,
восстановление из чужого дампа), расшифровка упадёт с ``ConnectorSecretError``, а не
вернёт чужой токен. GCM уже даёт целостность, AAD добавляет к ней привязку к скоупу.

Класс чистый: ни сети, ни диска, ни логов. Материал ключа никогда не попадает в repr —
это ``str`` параметра конструктора, который нигде не сохраняется.
"""

from __future__ import annotations

import base64
import secrets

from typing import Final

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

_VERSION: Final = "v1"
_NONCE_BYTES: Final = 12
_HKDF_SALT: Final = b"palatium-connectors"
_HKDF_INFO: Final = b"connector-secret-v1"
_MAX_SEALED_LENGTH: Final = 64 * 1024


class ConnectorSecretError(RuntimeError):
    """Секрет не расшифровывается: чужой ключ, другая AAD или повреждённый шифротекст."""


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    padded = text + "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def derive_key(key_material: str) -> bytes:
    """32-байтный ключ AES из произвольной строки ``CONNECTORS_SECRET_KEY``.

    Хеширование вместо требования «ровно 32 байта base64»: оператор копирует обычную
    строку из менеджера секретов, и требование к её формату — ещё один способ уронить
    старт. Длина материала всё равно проверяется (минимум 16 символов), иначе ключ из
    трёх букв даёт ложное чувство защиты.
    """
    material = key_material.strip()
    if len(material) < 16:
        msg = "CONNECTORS_SECRET_KEY must be at least 16 characters"
        raise ValueError(msg)
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_HKDF_SALT,
        info=_HKDF_INFO,
    ).derive(material.encode("utf-8"))


class ConnectorSecretBox:
    """AES-256-GCM seal/open для JSON-полезной нагрузки токенов."""

    def __init__(self, key_material: str) -> None:
        self._key = derive_key(key_material)

    def seal(self, plaintext: bytes, *, aad: str) -> str:
        """Вернуть ``v1.<nonce>.<ciphertext>``; nonce — свежий на каждый вызов."""
        if not aad.strip():
            msg = "connector secret requires a non-empty aad"
            raise ValueError(msg)
        nonce = secrets.token_bytes(_NONCE_BYTES)
        sealed = AESGCM(self._key).encrypt(nonce, plaintext, aad.encode("utf-8"))
        return f"{_VERSION}.{_b64e(nonce)}.{_b64e(sealed)}"

    def open(self, token: str, *, aad: str) -> bytes:
        """Расшифровать; любое расхождение ключа/AAD/целостности — ``ConnectorSecretError``."""
        if not aad.strip():
            msg = "connector secret requires a non-empty aad"
            raise ValueError(msg)
        if len(token) > _MAX_SEALED_LENGTH:
            raise ConnectorSecretError("connector secret payload is too large")
        parts = token.split(".")
        if len(parts) != 3 or parts[0] != _VERSION:
            raise ConnectorSecretError("connector secret has an unsupported format")
        try:
            nonce = _b64d(parts[1])
            payload = _b64d(parts[2])
        except (ValueError, UnicodeError) as exc:
            raise ConnectorSecretError("connector secret is not valid base64") from exc
        if len(nonce) != _NONCE_BYTES:
            raise ConnectorSecretError("connector secret has an invalid nonce")
        try:
            return AESGCM(self._key).decrypt(nonce, payload, aad.encode("utf-8"))
        except InvalidTag as exc:
            raise ConnectorSecretError("connector secret failed authentication") from exc


def secret_aad(*, user_id: str, plugin_id: str) -> str:
    """AAD связи: шифротекст одного пользователя не расшифруется под другим."""
    uid = user_id.strip()
    pid = plugin_id.strip()
    if not uid or not pid:
        msg = "connector secret aad requires user_id and plugin_id"
        raise ValueError(msg)
    return f"{uid}:{pid}"


__all__ = ["ConnectorSecretBox", "ConnectorSecretError", "derive_key", "secret_aad"]
