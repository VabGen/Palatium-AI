# tests/unit/test_oauth_domain.py

"""URL согласия и разбор ответа провайдера (ADR-0043 S4.1).

Живой Google проверить нельзя в CI, поэтому контракт с провайдером держится здесь:
``code_challenge_method=S256``, фиксированный порядок параметров, ``offline_access`` у
Entra и отказ при любом ``error`` в теле ответа. Ошибка в этих деталях не видна в тестах
сервиса с фейковым HTTP — она видна только человеку, которому провайдер отвечает
«invalid_request».
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest

from palatium_ai.domain.integrations.oauth import (
    GOOGLE_AUTHORIZE_ENDPOINT,
    GOOGLE_TOKEN_ENDPOINT,
    OAuthClientSpec,
    OAuthTokenResponseError,
    OAuthTokens,
    authorize_url,
    code_challenge_s256,
    connection_expires_at,
    microsoft_endpoints,
    parse_token_response,
    token_request_form,
)

_RFC_VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
_RFC_CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
_VERIFIER = "a" * 64


def _spec(provider: str = "google") -> OAuthClientSpec:
    return OAuthClientSpec(
        provider="microsoft" if provider == "microsoft" else "google",
        client_id="client-id",
        client_secret="client-secret",
        redirect_uri="https://app.example/api/connectors/google/callback",
        authorize_endpoint=GOOGLE_AUTHORIZE_ENDPOINT,
        token_endpoint=GOOGLE_TOKEN_ENDPOINT,
    )


def _params(url: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(url).query)


def test_pkce_matches_the_rfc_7636_test_vector() -> None:
    """Вектор из RFC — единственная внешняя гарантия, что S256 посчитан верно."""
    assert code_challenge_s256(_RFC_VERIFIER) == _RFC_CHALLENGE


@pytest.mark.parametrize("verifier", ("short", "a" * 42, "a" * 129, "   "))
def test_pkce_rejects_verifiers_outside_the_rfc_length(verifier: str) -> None:
    with pytest.raises(ValueError, match=r"43\.\.128"):
        code_challenge_s256(verifier)


def test_authorize_url_carries_pkce_and_state() -> None:
    url = authorize_url(
        _spec(),
        state="state-value",
        code_verifier=_VERIFIER,
        scopes=("https://www.googleapis.com/auth/gmail.modify",),
    )

    assert url.startswith(GOOGLE_AUTHORIZE_ENDPOINT + "?")
    params = _params(url)
    assert params["response_type"] == ["code"]
    assert params["client_id"] == ["client-id"]
    assert params["redirect_uri"] == [_spec().redirect_uri]
    assert params["state"] == ["state-value"]
    assert params["code_challenge_method"] == ["S256"]
    assert params["code_challenge"] == [code_challenge_s256(_VERIFIER)]
    assert params["scope"] == ["https://www.googleapis.com/auth/gmail.modify"]


def test_authorize_url_order_is_fixed_and_provider_extras_come_last() -> None:
    """Порядок — часть контракта: тест ловит случайную перестановку при рефакторинге."""
    spec = OAuthClientSpec(
        provider="google",
        client_id="client-id",
        client_secret="client-secret",
        redirect_uri="https://app.example/cb",
        authorize_endpoint=GOOGLE_AUTHORIZE_ENDPOINT,
        token_endpoint=GOOGLE_TOKEN_ENDPOINT,
        extra_authorize_params=(("access_type", "offline"), ("prompt", "consent")),
    )

    keys = [
        part.split("=", 1)[0]
        for part in urlsplit(authorize_url(spec, state="s", code_verifier=_VERIFIER, scopes=("a",))).query.split("&")
    ]

    assert keys == [
        "response_type",
        "client_id",
        "redirect_uri",
        "scope",
        "state",
        "code_challenge",
        "code_challenge_method",
        "access_type",
        "prompt",
    ]


def test_microsoft_consent_adds_offline_access_once() -> None:
    """Без ``offline_access`` Entra не выдаёт refresh token — связь умрёт через час."""
    spec = OAuthClientSpec(
        provider="microsoft",
        client_id="client-id",
        client_secret="client-secret",
        redirect_uri="https://app.example/cb",
        authorize_endpoint="https://login.microsoftonline.com/tid/oauth2/v2.0/authorize",
        token_endpoint="https://login.microsoftonline.com/tid/oauth2/v2.0/token",
    )

    scopes = _params(authorize_url(spec, state="s", code_verifier=_VERIFIER, scopes=("Mail.Read",)))["scope"][0]

    assert scopes == "Mail.Read offline_access"


def test_microsoft_does_not_duplicate_offline_access() -> None:
    spec = OAuthClientSpec(
        provider="microsoft",
        client_id="client-id",
        client_secret="client-secret",
        redirect_uri="https://app.example/cb",
        authorize_endpoint="https://login.microsoftonline.com/tid/oauth2/v2.0/authorize",
        token_endpoint="https://login.microsoftonline.com/tid/oauth2/v2.0/token",
    )

    scopes = _params(authorize_url(spec, state="s", code_verifier=_VERIFIER, scopes=("Mail.Read", "offline_access")))["scope"][0]

    assert scopes.count("offline_access") == 1


def test_google_does_not_get_offline_access() -> None:
    scopes = _params(authorize_url(_spec(), state="s", code_verifier=_VERIFIER, scopes=("gmail",)))["scope"][0]

    assert scopes == "gmail"


@pytest.mark.parametrize("field", ("client_id", "redirect_uri"))
def test_authorize_url_refuses_blank_required_values(field: str) -> None:
    """Пустой client_id/redirect_uri — не «почти настроено», а отказ до сети."""
    values = {
        "client_id": "client-id",
        "client_secret": "client-secret",
        "redirect_uri": "https://app.example/cb",
        "authorize_endpoint": GOOGLE_AUTHORIZE_ENDPOINT,
        "token_endpoint": GOOGLE_TOKEN_ENDPOINT,
    }
    values[field] = "  "
    spec = OAuthClientSpec(provider="google", **values)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match=field):
        authorize_url(spec, state="s", code_verifier=_VERIFIER, scopes=("gmail",))


def test_authorize_url_refuses_a_blank_state() -> None:
    """Пустой state превращает CSRF-защиту в фикцию."""
    with pytest.raises(ValueError, match="state"):
        authorize_url(_spec(), state="   ", code_verifier=_VERIFIER, scopes=("gmail",))


def test_authorize_url_requires_at_least_one_scope() -> None:
    with pytest.raises(ValueError, match="at least one scope"):
        authorize_url(_spec(), state="s", code_verifier=_VERIFIER, scopes=(" ", ""))


def test_token_form_uses_the_same_code_verifier() -> None:
    form = token_request_form(_spec(), code="auth-code", code_verifier=_VERIFIER)

    assert form == {
        "grant_type": "authorization_code",
        "code": "auth-code",
        "redirect_uri": _spec().redirect_uri,
        "client_id": "client-id",
        "client_secret": "client-secret",
        "code_verifier": _VERIFIER,
    }


@pytest.mark.parametrize("field, value", (("code", " "), ("code_verifier", "")))
def test_token_form_refuses_blank_code_and_verifier(field: str, value: str) -> None:
    kwargs = {"code": "auth-code", "code_verifier": _VERIFIER}
    kwargs[field] = value

    with pytest.raises(ValueError):
        token_request_form(_spec(), **kwargs)


def test_parse_accepts_a_normal_google_payload() -> None:
    tokens = parse_token_response(
        {
            "access_token": "ya29.token",
            "token_type": "Bearer",
            "refresh_token": "1//refresh",
            "scope": "https://www.googleapis.com/auth/gmail.modify openid",
            "expires_in": 3599,
            "refresh_token_expires_in": 604800,
        }
    )

    assert tokens == OAuthTokens(
        access_token="ya29.token",
        token_type="Bearer",
        refresh_token="1//refresh",
        scopes=("https://www.googleapis.com/auth/gmail.modify", "openid"),
        expires_in=3599,
        refresh_expires_in=604800,
    )


def test_parse_normalizes_token_type_case() -> None:
    assert parse_token_response({"access_token": "t", "token_type": "bearer"}).token_type == "Bearer"


def test_parse_defaults_the_missing_token_type_to_bearer() -> None:
    assert parse_token_response({"access_token": "t"}).token_type == "Bearer"


def test_parse_rejects_a_non_bearer_token_type() -> None:
    with pytest.raises(OAuthTokenResponseError, match="unsupported token_type"):
        parse_token_response({"access_token": "t", "token_type": "mac"})


def test_parse_turns_a_provider_error_into_a_refusal() -> None:
    """Тело с ``error`` не должно давать «токены без access_token» — это отказ."""
    with pytest.raises(OAuthTokenResponseError, match="provider rejected"):
        parse_token_response({"error": "invalid_grant", "error_description": "Bad Request"})


def test_parse_error_without_description_still_names_the_code() -> None:
    with pytest.raises(OAuthTokenResponseError, match="invalid_grant"):
        parse_token_response({"error": "invalid_grant"})


def test_parse_rejects_payloads_without_a_usable_access_token() -> None:
    with pytest.raises(OAuthTokenResponseError, match="no access_token"):
        parse_token_response({"token_type": "Bearer"})
    with pytest.raises(OAuthTokenResponseError, match="no access_token"):
        parse_token_response({"access_token": "   "})


def test_parse_rejects_a_non_object_payload() -> None:
    with pytest.raises(OAuthTokenResponseError, match="non-object"):
        parse_token_response(["not", "a", "dict"])


def test_parse_ignores_malformed_optionals() -> None:
    tokens = parse_token_response(
        {
            "access_token": "t",
            "expires_in": "not-a-number",
            "refresh_token_expires_in": -5,
            "refresh_token": "",
            "scope": 42,
        }
    )

    assert tokens.expires_in is None
    assert tokens.refresh_expires_in is None
    assert tokens.refresh_token is None
    assert tokens.scopes == ()


def test_connection_expiry_is_unknown_without_a_refresh_lifetime() -> None:
    """«Неизвестно» нельзя превращать в «час» — карточка просила бы вход каждый час."""
    now = datetime(2026, 1, 1, tzinfo=UTC)
    tokens = OAuthTokens(
        access_token="t",
        token_type="Bearer",
        refresh_token="r",
        scopes=(),
        expires_in=3600,
        refresh_expires_in=None,
    )

    assert connection_expires_at(tokens, now=now) is None


def test_connection_expiry_uses_the_refresh_lifetime() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    tokens = OAuthTokens(
        access_token="t",
        token_type="Bearer",
        refresh_token="r",
        scopes=(),
        expires_in=3600,
        refresh_expires_in=604800,
    )

    assert connection_expires_at(tokens, now=now) == now + timedelta(days=7)


def test_microsoft_endpoints_are_scoped_to_the_tenant() -> None:
    authorize, token = microsoft_endpoints("tenant-42")

    assert authorize == "https://login.microsoftonline.com/tenant-42/oauth2/v2.0/authorize"
    assert token == "https://login.microsoftonline.com/tenant-42/oauth2/v2.0/token"


def test_microsoft_endpoints_refuse_a_blank_tenant() -> None:
    with pytest.raises(ValueError, match="TENANT_ID"):
        microsoft_endpoints("  ")
