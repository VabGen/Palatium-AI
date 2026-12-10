# src/palatium_ai/domain/integrations/oauth.py

"""OAuth 2.0 authorization-code + PKCE как чистая функция (ADR-0043 S4.1).

Домен не ходит в сеть и не читает env: он умеет собрать URL согласия, тело обмена
``code`` и разобрать ответ провайдера. Всё, что зависит от развёртывания (адреса
провайдера, client id/secret, redirect URI), приходит в ``OAuthClientSpec`` — его
собирает application-слой из ``ConnectorsConfig``.

Почему это отдельный модуль, а не метод сервиса: URL согласия — контракт с провайдером
(порядок параметров, ``code_challenge_method=S256``, ``access_type=offline``). Ошибка здесь
не видна в тестах сервиса с фейковым HTTP и всплывает только у живого Google. Поэтому
каждый параметр проверяется юнит-тестом без сети.

Инварианты, которые держит модуль:
* ``state`` и ``code_verifier`` никогда не пустые — иначе CSRF/PKCE превращаются в фикцию;
* ``token_type`` — ``bearer`` (регистр не важен), иное значение не принимается;
* тело ответа провайдера с ``error`` не превращается в токены даже частично.
"""

from __future__ import annotations

import base64
import hashlib

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final, Literal
from urllib.parse import urlencode

#: Провайдеры, для которых в каталоге есть OAuth-коннекторы.
OAuthProvider = Literal["google", "microsoft"]

#: RFC 7636 §4.1: длина ``code_verifier`` в символах.
_PKCE_MIN: Final = 43
_PKCE_MAX: Final = 128

#: Минимальный набор параметров Microsoft, без которого refresh token не выдаётся.
_MS_OFFLINE_SCOPE: Final = "offline_access"

GOOGLE_AUTHORIZE_ENDPOINT: Final = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT: Final = "https://oauth2.googleapis.com/token"  # noqa: S105 — OAuth endpoint, not a secret
GOOGLE_USERINFO_ENDPOINT: Final = "https://openidconnect.googleapis.com/v1/userinfo"
GOOGLE_REVOKE_ENDPOINT: Final = "https://oauth2.googleapis.com/revoke"
_BEARER_TOKEN_TYPE: Final = "Bearer"  # noqa: S105 — OAuth token_type literal, not a credential


class OAuthError(RuntimeError):
    """Базовая ошибка OAuth-обмена; текст безопасен для лога и для UI."""


class OAuthTokenResponseError(OAuthError):
    """Провайдер вернул ``error`` или тело без пригодного ``access_token``."""


@dataclass(frozen=True, slots=True)
class OAuthClientSpec:
    """Всё, что знает только развёртывание: клиент и адреса конкретного провайдера."""

    provider: OAuthProvider
    client_id: str
    client_secret: str
    redirect_uri: str
    authorize_endpoint: str
    token_endpoint: str
    #: Дополнительные параметры согласия провайдера (``access_type=offline`` и т.п.).
    extra_authorize_params: tuple[tuple[str, str], ...] = ()
    #: OIDC userinfo: оттуда берётся «какой аккаунт подключён» для карточки.
    userinfo_endpoint: str | None = None
    #: Отзыв токена у провайдера. ``None`` — провайдер такого эндпоинта не даёт
    #: (Entra ID отзывает согласие только в портале), тогда отключение локальное.
    revoke_endpoint: str | None = None


@dataclass(frozen=True, slots=True)
class OAuthTokens:
    """Разобранный ответ token endpoint. Секреты живут только в памяти вызова."""

    access_token: str
    token_type: str
    refresh_token: str | None
    scopes: tuple[str, ...]
    expires_in: int | None
    refresh_expires_in: int | None


def microsoft_endpoints(tenant_id: str) -> tuple[str, str]:
    """Authorize/token endpoints тенанта Entra ID (общий облачный хост)."""
    tenant = tenant_id.strip()
    if not tenant:
        msg = "MS_GRAPH_TENANT_ID must not be empty"
        raise ValueError(msg)
    base = f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0"
    return f"{base}/authorize", f"{base}/token"


def microsoft_userinfo_endpoint() -> str:
    """OIDC userinfo Microsoft Graph: тот же контракт ``email``/``preferred_username``."""
    return "https://graph.microsoft.com/oidc/userinfo"


def parse_userinfo_email(payload: object) -> str | None:
    """Адрес аккаунта из userinfo; ``None`` — провайдер его не прислал.

    Только ``email``/``preferred_username``/``mail``: это подпись карточки, а не
    идентификатор пользователя. Странное значение (не адрес, слишком длинное) не
    превращается в «аккаунт» — лучше пустая строка, чем чужая подпись.
    """
    if not isinstance(payload, Mapping):
        return None
    for key in ("email", "preferred_username", "mail"):
        value = payload.get(key)
        if not isinstance(value, str):
            continue
        candidate = value.strip()
        if "@" in candidate and len(candidate) <= 320:
            return candidate
    return None


def code_challenge_s256(verifier: str) -> str:
    """``BASE64URL(SHA256(verifier))`` без паддинга — единственный метод, что мы просим."""
    cleaned = verifier.strip()
    if not _PKCE_MIN <= len(cleaned) <= _PKCE_MAX:
        msg = f"PKCE code_verifier must be {_PKCE_MIN}..{_PKCE_MAX} characters"
        raise ValueError(msg)
    digest = hashlib.sha256(cleaned.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _required(value: str, *, name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        msg = f"{name} must not be empty"
        raise ValueError(msg)
    return cleaned


def _scopes_for(spec: OAuthClientSpec, scopes: tuple[str, ...]) -> tuple[str, ...]:
    """Права из каталога + ``offline_access`` для Microsoft (иначе нет refresh token)."""
    cleaned = tuple(scope.strip() for scope in scopes if scope.strip())
    if not cleaned:
        msg = "OAuth consent requires at least one scope"
        raise ValueError(msg)
    if spec.provider == "microsoft" and _MS_OFFLINE_SCOPE not in cleaned:
        return (*cleaned, _MS_OFFLINE_SCOPE)
    return cleaned


def authorize_url(
    spec: OAuthClientSpec,
    *,
    state: str,
    code_verifier: str,
    scopes: tuple[str, ...],
) -> str:
    """URL согласия провайдера. Порядок параметров фиксирован — контракт тестируем.

    ``access_type=offline`` и ``prompt=consent`` у Google — требование продукта:
    без них повторный вход не возвращает refresh token, и связь умирает через час.
    """
    params: list[tuple[str, str]] = [
        ("response_type", "code"),
        ("client_id", _required(spec.client_id, name="client_id")),
        ("redirect_uri", _required(spec.redirect_uri, name="redirect_uri")),
        ("scope", " ".join(_scopes_for(spec, scopes))),
        ("state", _required(state, name="state")),
        ("code_challenge", code_challenge_s256(code_verifier)),
        ("code_challenge_method", "S256"),
        *spec.extra_authorize_params,
    ]
    return f"{spec.authorize_endpoint}?{urlencode(params)}"


def token_request_form(
    spec: OAuthClientSpec,
    *,
    code: str,
    code_verifier: str,
) -> dict[str, str]:
    """Тело POST на token endpoint: код, проверка PKCE и клиентские данные."""
    return {
        "grant_type": "authorization_code",
        "code": _required(code, name="code"),
        "redirect_uri": _required(spec.redirect_uri, name="redirect_uri"),
        "client_id": _required(spec.client_id, name="client_id"),
        "client_secret": _required(spec.client_secret, name="client_secret"),
        "code_verifier": _required(code_verifier, name="code_verifier"),
    }


def refresh_request_form(
    spec: OAuthClientSpec,
    *,
    refresh_token: str,
) -> dict[str, str]:
    """Тело POST обновления access token: ``grant_type=refresh_token`` + клиент.

    ``redirect_uri`` здесь не участвует: refresh не выдаёт новый код, и провайдер
    не сверяет адрес возврата.
    """
    return {
        "grant_type": "refresh_token",
        "refresh_token": _required(refresh_token, name="refresh_token"),
        "client_id": _required(spec.client_id, name="client_id"),
        "client_secret": _required(spec.client_secret, name="client_secret"),
    }


def _optional_int(payload: Mapping[str, object], key: str) -> int | None:
    raw = payload.get(key)
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int | float | str):
        return None
    try:
        value = int(raw)
    except TypeError, ValueError:
        return None
    return value if value > 0 else None


def parse_token_response(payload: object) -> OAuthTokens:
    """Разобрать ответ провайдера; ``error`` в теле — отказ, а не пустые токены."""
    if not isinstance(payload, Mapping):
        raise OAuthTokenResponseError("token endpoint returned a non-object payload")
    error = payload.get("error")
    if isinstance(error, str) and error.strip():
        description = payload.get("error_description")
        detail = description.strip() if isinstance(description, str) and description.strip() else error.strip()
        raise OAuthTokenResponseError(f"provider rejected the code exchange: {detail[:300]}")
    access_token = payload.get("access_token")
    if not isinstance(access_token, str) or not access_token.strip():
        raise OAuthTokenResponseError("token endpoint returned no access_token")
    token_type = payload.get("token_type")
    normalized_type = (token_type.strip() if isinstance(token_type, str) else "") or "Bearer"
    if normalized_type.casefold() != "bearer":
        raise OAuthTokenResponseError(f"unsupported token_type {normalized_type[:32]!r}")
    refresh_raw = payload.get("refresh_token")
    refresh_token = refresh_raw.strip() if isinstance(refresh_raw, str) and refresh_raw.strip() else None
    scope_raw = payload.get("scope")
    scopes = tuple(part for part in scope_raw.split() if part) if isinstance(scope_raw, str) else ()
    return OAuthTokens(
        access_token=access_token.strip(),
        token_type=_BEARER_TOKEN_TYPE,
        refresh_token=refresh_token,
        scopes=scopes,
        expires_in=_optional_int(payload, "expires_in"),
        refresh_expires_in=_optional_int(payload, "refresh_token_expires_in"),
    )


def connection_expires_at(tokens: OAuthTokens, *, now: datetime | None = None) -> datetime | None:
    """Когда умрёт связь (refresh token), а не когда протухнет access token.

    Google в режиме Testing возвращает ``refresh_token_expires_in`` — только тогда срок
    известен честно. Провайдер его не прислал — ``None``: «срок неизвестен» нельзя
    записывать как «час», иначе карточка каждый час просит переподключение.
    """
    if tokens.refresh_expires_in is None:
        return None
    clock = now or datetime.now(UTC)
    return clock + timedelta(seconds=tokens.refresh_expires_in)


__all__ = [
    "GOOGLE_AUTHORIZE_ENDPOINT",
    "GOOGLE_REVOKE_ENDPOINT",
    "GOOGLE_TOKEN_ENDPOINT",
    "GOOGLE_USERINFO_ENDPOINT",
    "OAuthClientSpec",
    "OAuthError",
    "OAuthProvider",
    "OAuthTokenResponseError",
    "OAuthTokens",
    "authorize_url",
    "code_challenge_s256",
    "connection_expires_at",
    "microsoft_endpoints",
    "microsoft_userinfo_endpoint",
    "parse_token_response",
    "parse_userinfo_email",
    "refresh_request_form",
    "token_request_form",
]
