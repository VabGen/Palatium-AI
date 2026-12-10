"""Environment hardening gates for staging/production."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from palatium_ai.core.config.connectors import ConnectorsConfig
from palatium_ai.presentation.app import _assert_environment_hardening

_GOOGLE_CLIENT = {
    "google_client_id": "client-id",
    "google_client_secret": "client-secret",
    "google_redirect_uri": "https://app.example/api/connectors/google/callback",
}


def _settings(
    *,
    environment: str = "staging",
    auth_enabled: bool = True,
    turn_budget: float = 1.0,
    daily_budget: float = 10.0,
    default_provider: str = "ollama",
    fallback: str = "openai",
    hitl_step_up_method: str = "idp_acr",
    jwt_algorithm: str = "RS256",
    jwt_secret: object | None = None,
    cors_origin_list: tuple[str, ...] = ("https://app.palatium.example",),
    hitl_signing_secret: object | None = None,
    notify_channels: tuple[str, ...] = ("webhook",),
    connectors: ConnectorsConfig | None = None,
) -> SimpleNamespace:
    llm = SimpleNamespace(
        default_provider=default_provider,
        fallback_providers=fallback,
        build_provider_chain=lambda primary: tuple(
            dict.fromkeys(
                [
                    primary,
                    *[name.strip().lower() for name in fallback.split(",") if name.strip() and name.strip().lower() != primary],
                ]
            )
        ),
    )
    return SimpleNamespace(
        app=SimpleNamespace(environment=environment),
        security=SimpleNamespace(
            auth_enabled=auth_enabled,
            hitl_step_up_method=hitl_step_up_method,
            jwt_algorithm=jwt_algorithm,
            jwt_secret=jwt_secret,
            cors_origin_list=cors_origin_list,
            hitl_signing_secret=hitl_signing_secret,
            hitl_notify_external_channels=notify_channels,
        ),
        observability=SimpleNamespace(
            turn_cost_budget_usd=turn_budget,
            daily_cost_budget_usd=daily_budget,
        ),
        llm=llm,
        connectors=connectors if connectors is not None else ConnectorsConfig(_env_file=None),  # type: ignore[call-arg]
    )


def test_hardening_skipped_in_development() -> None:
    _assert_environment_hardening(
        _settings(environment="development", auth_enabled=False, turn_budget=0, daily_budget=0, fallback="")
    )


def test_hardening_requires_auth_budgets_and_fallback() -> None:
    with pytest.raises(RuntimeError, match="AUTH_ENABLED"):
        _assert_environment_hardening(_settings(auth_enabled=False))
    with pytest.raises(RuntimeError, match="TURN_COST_BUDGET"):
        _assert_environment_hardening(_settings(turn_budget=0))
    with pytest.raises(RuntimeError, match="DAILY_COST_BUDGET"):
        _assert_environment_hardening(_settings(daily_budget=0))
    with pytest.raises(RuntimeError, match="LLM_FALLBACK"):
        _assert_environment_hardening(_settings(fallback=""))
    with pytest.raises(RuntimeError, match="HITL_STEP_UP_METHOD"):
        _assert_environment_hardening(_settings(hitl_step_up_method="hmac_stub"))
    _assert_environment_hardening(_settings())
    _assert_environment_hardening(_settings(hitl_step_up_method="webauthn"))


def test_hardening_rejects_weak_hs_issuer_secret() -> None:
    weak = SimpleNamespace(get_secret_value=lambda: "change-me-dev-only-min-32-chars!!")
    with pytest.raises(RuntimeError, match="lab placeholder"):
        _assert_environment_hardening(_settings(jwt_algorithm="HS256", jwt_secret=weak))


def test_hardening_rejects_short_hs_issuer_secret() -> None:
    short = SimpleNamespace(get_secret_value=lambda: "short-secret")
    with pytest.raises(RuntimeError, match="at least 32"):
        _assert_environment_hardening(_settings(jwt_algorithm="HS256", jwt_secret=short))


def test_hardening_accepts_palatium_hs_issuer() -> None:
    strong = SimpleNamespace(get_secret_value=lambda: "palatium-issuer-" + ("x" * 40))
    _assert_environment_hardening(_settings(jwt_algorithm="HS256", jwt_secret=strong))


def test_hardening_rejects_loopback_cors_in_production() -> None:
    with pytest.raises(RuntimeError, match="loopback"):
        _assert_environment_hardening(_settings(cors_origin_list=("http://localhost:8000",)))
    with pytest.raises(RuntimeError, match="loopback"):
        _assert_environment_hardening(_settings(cors_origin_list=("https://app.example", "http://127.0.0.1:8000")))


def test_hardening_rejects_short_hitl_signing_secret() -> None:
    short_secret = SimpleNamespace(get_secret_value=lambda: "too-short")
    with pytest.raises(RuntimeError, match="HITL_SIGNING_SECRET"):
        _assert_environment_hardening(_settings(hitl_signing_secret=short_secret))


def test_hardening_accepts_asymmetric_jwt_and_public_cors() -> None:
    long_secret = SimpleNamespace(get_secret_value=lambda: "x" * 48)
    _assert_environment_hardening(
        _settings(jwt_algorithm="ES256", cors_origin_list=("https://app.palatium.example",), hitl_signing_secret=long_secret)
    )


def test_hardening_requires_oob_hitl_notify_channel() -> None:
    """An escalation that only reaches the process log never pages a human (020)."""
    with pytest.raises(RuntimeError, match="HITL_NOTIFY"):
        _assert_environment_hardening(_settings(notify_channels=()))


@pytest.mark.parametrize("channel", ("webhook", "email", "slack"))
def test_hardening_accepts_any_single_oob_notify_channel(channel: str) -> None:
    _assert_environment_hardening(_settings(notify_channels=(channel,)))


def test_dev_is_not_required_to_configure_notify_channel() -> None:
    _assert_environment_hardening(_settings(environment="development", notify_channels=()))


# ── OAuth-клиенты коннекторов (ADR-0043 S4.1) ─────────────────────────────


def test_hardening_rejects_an_oauth_client_without_a_token_key() -> None:
    """Пользователь дойдёт до согласия и вернётся в 503 — это ловится на старте."""
    with pytest.raises(RuntimeError, match="CONNECTORS_SECRET_KEY"):
        _assert_environment_hardening(_settings(connectors=ConnectorsConfig(_env_file=None, **_GOOGLE_CLIENT)))  # type: ignore[call-arg]


def test_hardening_rejects_a_token_key_too_short_to_protect_anything() -> None:
    with pytest.raises(RuntimeError, match="at least 16"):
        _assert_environment_hardening(
            _settings(
                connectors=ConnectorsConfig(  # type: ignore[call-arg]
                    _env_file=None,
                    **_GOOGLE_CLIENT,
                    secret_key="short",
                    post_connect_redirect="https://ui.example/plugins",
                )
            )
        )


def test_hardening_rejects_oauth_without_a_return_address() -> None:
    """Без адреса возврата согласие состоялось, а UI об этом не узнает."""
    with pytest.raises(RuntimeError, match="CONNECTORS_POST_CONNECT_REDIRECT"):
        _assert_environment_hardening(
            _settings(
                connectors=ConnectorsConfig(  # type: ignore[call-arg]
                    _env_file=None,
                    **_GOOGLE_CLIENT,
                    secret_key="test-connectors-key-material-0123456789",
                )
            )
        )


def test_hardening_rejects_an_oauth_client_without_its_redirect_uri() -> None:
    """`admin_configured` считается по клиенту, поэтому адрес возврата стережёт старт.

    Иначе карточка предложила бы «Подключить», а вход закончился бы 409 уже после
    согласия пользователя.
    """
    with pytest.raises(RuntimeError, match="GOOGLE_OAUTH_REDIRECT_URI"):
        _assert_environment_hardening(
            _settings(
                connectors=ConnectorsConfig(  # type: ignore[call-arg]
                    _env_file=None,
                    google_client_id="client-id",
                    google_client_secret="client-secret",
                    secret_key="test-connectors-key-material-0123456789",
                    post_connect_redirect="https://ui.example/plugins",
                )
            )
        )


def test_a_configured_client_is_id_and_secret_only() -> None:
    """Модель: `admin_configured` зависит только от наличия client id/secret."""
    config = ConnectorsConfig(_env_file=None, google_client_id="client-id", google_client_secret="client-secret")  # type: ignore[call-arg]

    assert config.google_configured() is True
    assert config.configured_providers() == frozenset({"google"})
    assert config.providers_missing_redirect() == frozenset({"google"})

    partial = ConnectorsConfig(_env_file=None, google_client_id="client-id")  # type: ignore[call-arg]
    assert partial.google_configured() is False


def test_microsoft_falls_back_to_the_common_tenant() -> None:
    """Приложение Entra без тенанта — мультитенантное: адрес authorize всё равно есть."""
    config = ConnectorsConfig(_env_file=None, ms_graph_client_id="c", ms_graph_client_secret="s")  # type: ignore[call-arg]

    assert config.microsoft_configured() is True
    assert config.ms_graph_tenant_or_common() == "common"


def test_hardening_accepts_a_fully_configured_oauth_client() -> None:
    _assert_environment_hardening(
        _settings(
            connectors=ConnectorsConfig(  # type: ignore[call-arg]
                _env_file=None,
                **_GOOGLE_CLIENT,
                secret_key="test-connectors-key-material-0123456789",
                post_connect_redirect="https://ui.example/plugins",
            )
        )
    )


def test_connectors_without_clients_need_no_key() -> None:
    """Развёртывание без коннекторов законно: гейт молчит, а не требует ключ «на всякий»."""
    _assert_environment_hardening(_settings(connectors=ConnectorsConfig(_env_file=None)))  # type: ignore[call-arg]
