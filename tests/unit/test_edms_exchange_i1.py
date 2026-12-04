"""I1: fail-closed EDMS exchange (prod-guard, Origin, rate limit, orgId, leak)."""

from __future__ import annotations

import logging

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from palatium_ai.core.config.app import AppConfig
from palatium_ai.core.config.mcp import MCPConfig
from palatium_ai.core.config.memory import MemoryConfig
from palatium_ai.core.config.security import SecurityConfig
from palatium_ai.core.config.settings import Settings
from palatium_ai.core.logging.context import user_id_var
from palatium_ai.core.security.inbound_bearer import bind_inbound_bearer
from palatium_ai.core.security.sed_bearer_context import bind_sed_bearer
from palatium_ai.infrastructure.mcp.base import MCPJsonRpcClient
from palatium_ai.presentation.api.routers import auth as auth_router
from palatium_ai.presentation.middleware.auth import AuthMiddleware
from palatium_ai.presentation.middleware.edms_exchange_origin import EdmsExchangeOriginMiddleware
from palatium_ai.presentation.middleware.rate_limit import FixedWindowCounter, RateLimitMiddleware
from palatium_ai.presentation.security.jwt import JwtTokenService

_MARKER_SED = "MARKER_SED_BEARER_i1_do_not_log_xyz"
_MARKER_REFRESH = "MARKER_REFRESH_TOKEN_i1_do_not_log_abc"
_ORIGIN = "https://next.edo.iba"
_REAL_HTTPX_ASYNC_CLIENT = httpx.AsyncClient


def _security(**kwargs: object) -> SecurityConfig:
    values: dict[str, object] = {
        "jwt_secret": "phase3-test-secret-key-32chars!!",
        "jwt_algorithm": "HS256",
        "auth_enabled": True,
        "cors_origins": _ORIGIN,
        "api_rate_limit": 100,
        "api_rate_limit_window_seconds": 60,
        "api_rate_limit_path_prefixes": "/api/auth/edms-exchange",
    }
    values.update(kwargs)
    return SecurityConfig(_env_file=None, **values)  # type: ignore[call-arg, arg-type]


def _deployed_settings(**mcp_kwargs: object) -> Settings:
    """Production Settings with I1.1-valid CORS + BASE_URL (distinct host from Origins)."""
    return Settings(
        app=AppConfig(environment="production"),
        memory=MemoryConfig(backend="postgres"),
        security=_security(),
        mcp=_mcp(**mcp_kwargs),
    )


def _mcp(**kwargs: object) -> MCPConfig:
    values: dict[str, object] = {
        "edms_base_url": "https://edms.test",
        "edms_tls_verify": False,
        "edms_exchange_ttl_seconds": 600,
        "edms_sed_bearer_source": "store",
        "edms_forward_inbound_bearer": False,
        "edms_user_bearer": None,
        "edms_exchange_origins": _ORIGIN,
        "edms_exchange_rate_limit": 10,
        "edms_exchange_rate_limit_window_seconds": 60,
        "edms_sed_bearer_ttl_cap": 900,
        "edms_exchange_subject_rate_limit": 100,
        "edms_exchange_subject_rate_limit_window_seconds": 60,
    }
    values.update(kwargs)
    return MCPConfig(_env_file=None, **values)  # type: ignore[call-arg, arg-type]


def test_prod_guard_smoke_refused() -> None:
    with pytest.raises(ValidationError, match="EDMS_SED_BEARER_SOURCE"):
        _deployed_settings(edms_sed_bearer_source="smoke")


def test_prod_guard_inbound_refused() -> None:
    with pytest.raises(ValidationError, match="EDMS_SED_BEARER_SOURCE"):
        _deployed_settings(edms_sed_bearer_source="inbound")


def test_staging_guard_smoke_refused() -> None:
    with pytest.raises(ValidationError, match="EDMS_SED_BEARER_SOURCE"):
        Settings(
            app=AppConfig(environment="staging"),
            memory=MemoryConfig(backend="postgres"),
            security=_security(),
            mcp=_mcp(edms_sed_bearer_source="smoke"),
        )


def test_prod_guard_store_ok() -> None:
    settings = _deployed_settings(edms_sed_bearer_source="store")
    assert settings.mcp.resolve_sed_bearer_source() == "store"


def test_unknown_environment_refused() -> None:
    with pytest.raises(ValidationError, match="environment"):
        AppConfig(environment="lab")  # type: ignore[arg-type]


def test_empty_environment_refused() -> None:
    with pytest.raises(ValidationError, match="environment"):
        AppConfig(environment="")  # type: ignore[arg-type]


def test_lab_smoke_ok() -> None:
    settings = Settings(
        app=AppConfig(environment="development"),
        mcp=_mcp(edms_sed_bearer_source="smoke", edms_exchange_origins=""),
    )
    assert settings.mcp.resolve_sed_bearer_source() == "smoke"


def test_prod_nonempty_smoke_bearer_refused() -> None:
    with pytest.raises(ValidationError, match="EDMS_USER_BEARER"):
        _deployed_settings(edms_sed_bearer_source="store", edms_user_bearer="not-empty")


def test_prod_empty_origins_refused() -> None:
    with pytest.raises(ValidationError, match="EDMS_EXCHANGE_ORIGINS"):
        _deployed_settings(edms_sed_bearer_source="store", edms_exchange_origins="")


def test_prod_forward_inbound_refused() -> None:
    """Deployed: forward inbound forbidden (covers true + source!=inbound and lab-only inbound)."""
    with pytest.raises(ValidationError, match="EDMS_FORWARD_INBOUND_BEARER"):
        _deployed_settings(edms_sed_bearer_source="store", edms_forward_inbound_bearer=True)


def test_staging_nonempty_smoke_bearer_refused() -> None:
    with pytest.raises(ValidationError, match="EDMS_USER_BEARER"):
        Settings(
            app=AppConfig(environment="staging"),
            memory=MemoryConfig(backend="postgres"),
            security=_security(),
            mcp=_mcp(edms_sed_bearer_source="store", edms_user_bearer="lab-smoke-secret"),
        )


def test_prod_empty_base_url_refused() -> None:
    with pytest.raises(ValidationError, match="EDMS_BASE_URL"):
        _deployed_settings(edms_base_url=None)


def test_prod_http_base_url_refused() -> None:
    with pytest.raises(ValidationError, match="https"):
        _deployed_settings(edms_base_url="http://edms.edo.iba")


def test_prod_base_url_userinfo_refused() -> None:
    with pytest.raises(ValidationError, match="userinfo"):
        _deployed_settings(edms_base_url="https://user:pass@edms.edo.iba")


def test_prod_base_url_path_refused() -> None:
    with pytest.raises(ValidationError, match="path"):
        _deployed_settings(edms_base_url="https://edms.edo.iba/api")


def test_prod_base_url_query_refused() -> None:
    with pytest.raises(ValidationError, match="query"):
        _deployed_settings(edms_base_url="https://edms.edo.iba?x=1")


def test_prod_base_url_same_host_as_origin_refused() -> None:
    with pytest.raises(ValidationError, match="must not match"):
        _deployed_settings(edms_base_url="https://Next.edo.iba/")


def test_prod_base_url_host_compare_ignores_case_and_slash() -> None:
    """SPA host collision uses hostname only — trailing slash / case must still refuse."""
    with pytest.raises(ValidationError, match="must not match"):
        _deployed_settings(edms_base_url="https://NEXT.edo.iba")


def test_prod_cors_placeholder_refused() -> None:
    with pytest.raises(ValidationError, match="CORS_ORIGINS"):
        Settings(
            app=AppConfig(environment="production"),
            memory=MemoryConfig(backend="postgres"),
            security=_security(cors_origins="https://staging.example.com"),
            mcp=_mcp(),
        )


def test_prod_cors_substring_false_positive_avoided() -> None:
    """``myexample.com`` is not a placeholder suffix hit."""
    settings = Settings(
        app=AppConfig(environment="production"),
        memory=MemoryConfig(backend="postgres"),
        security=_security(cors_origins="https://app.myexample.com"),
        mcp=_mcp(edms_exchange_origins="https://spa.myexample.com"),
    )
    assert settings.security.cors_origin_list == ("https://app.myexample.com",)


def test_exchange_origins_wildcard_refused_at_config() -> None:
    with pytest.raises(ValidationError, match="wildcard"):
        MCPConfig(_env_file=None, edms_exchange_origins="https://a.example,*")  # type: ignore[call-arg]


def _patch_httpx(
    monkeypatch: pytest.MonkeyPatch,
    handler: object,
) -> tuple[list[httpx.Request], type[httpx.AsyncClient]]:
    seen: list[httpx.Request] = []
    real = _REAL_HTTPX_ASYNC_CLIENT

    class _Fake:
        def __init__(self, *args: object, **kwargs: object) -> None:
            transport = httpx.MockTransport(
                lambda request: (seen.append(request), handler(request))[1]  # type: ignore[misc]
            )
            self._inner = real(transport=transport)

        async def __aenter__(self) -> httpx.AsyncClient:
            return self._inner

        async def __aexit__(self, *args: object) -> None:
            await self._inner.aclose()

    monkeypatch.setattr(auth_router.httpx, "AsyncClient", _Fake)
    return seen, real


def _me_calls(seen: list[httpx.Request]) -> list[httpx.Request]:
    """Only the exchange's ``employee/me`` calls.

    The handler also issues a documented best-effort ``employee/{id}`` chrome
    fetch for the Settings card; it must not change these call-count assertions.
    """
    return [request for request in seen if request.url.path.endswith("/api/employee/me")]


def _exchange_app(
    *,
    origins: tuple[str, ...] = (_ORIGIN,),
    exchange_rate_limit: int | None = None,
) -> tuple[FastAPI, AsyncMock]:
    # Shared API budget stays high so exchange 429 cannot be blamed on API_RATE_LIMIT.
    security = _security(api_rate_limit=100)
    tokens = JwtTokenService(security)
    store = AsyncMock()
    store.put = AsyncMock()
    mcp_kwargs: dict[str, object] = {
        "edms_exchange_origins": ",".join(origins) if origins else "",
    }
    if exchange_rate_limit is not None:
        mcp_kwargs["edms_exchange_rate_limit"] = exchange_rate_limit
    mcp = _mcp(**mcp_kwargs)
    limit = mcp.edms_exchange_rate_limit
    window = mcp.edms_exchange_rate_limit_window_seconds
    app = FastAPI()
    app.state.settings = SimpleNamespace(
        mcp=mcp,
        app=SimpleNamespace(environment="development"),
        security=security,
    )
    app.state.token_service = tokens
    app.state.resources = SimpleNamespace(sed_bearer_store=store)
    app.state.edms_exchange_subject_limiter = FixedWindowCounter(
        limit=mcp.edms_exchange_subject_rate_limit,
        window_seconds=mcp.edms_exchange_subject_rate_limit_window_seconds,
    )
    app.include_router(auth_router.router, prefix="/api/auth")
    # Mirror app.py: dedicated exchange RL from EDMS_EXCHANGE_RATE_LIMIT*, then Origin, Auth.
    app.add_middleware(
        RateLimitMiddleware,
        limit=limit,
        window_seconds=window,
        path_prefixes=(RateLimitMiddleware.EXCHANGE_PATH,),
    )
    app.add_middleware(EdmsExchangeOriginMiddleware, allowed_origins=origins)
    app.add_middleware(AuthMiddleware, security=security, token_service=tokens)
    return app, store


def test_origin_missing_403_no_sed(monkeypatch: pytest.MonkeyPatch) -> None:
    seen, _real_async = _patch_httpx(
        monkeypatch,
        lambda _r: httpx.Response(200, json={"id": "u1", "orgId": "114"}),
    )
    app, store = _exchange_app()
    client = TestClient(app)
    response = client.post("/api/auth/edms-exchange", headers={"Authorization": "Bearer sed"})
    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}
    assert seen == []
    store.put.assert_not_awaited()


def test_origin_foreign_403_no_sed(monkeypatch: pytest.MonkeyPatch) -> None:
    seen, _real_async = _patch_httpx(
        monkeypatch,
        lambda _r: httpx.Response(200, json={"id": "u1", "orgId": "114"}),
    )
    app, store = _exchange_app()
    client = TestClient(app)
    response = client.post(
        "/api/auth/edms-exchange",
        headers={"Authorization": "Bearer sed", "Origin": "https://evil.example"},
    )
    assert response.status_code == 403
    assert seen == []
    store.put.assert_not_awaited()


def test_origin_allowed_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    seen, _real_async = _patch_httpx(
        monkeypatch,
        lambda _r: httpx.Response(200, json={"id": "user-1", "orgId": "114"}),
    )
    app, store = _exchange_app()
    client = TestClient(app)
    response = client.post(
        "/api/auth/edms-exchange",
        headers={"Authorization": "Bearer sed", "Origin": _ORIGIN},
    )
    assert response.status_code == 200, response.text
    assert len(_me_calls(seen)) == 1
    store.put.assert_awaited()


def test_rate_limit_429_caps_sed_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """N+1 uses EDMS_EXCHANGE_RATE_LIMIT default (10), not shared API_RATE_LIMIT=100."""
    seen, _real_async = _patch_httpx(
        monkeypatch,
        lambda _r: httpx.Response(200, json={"id": "user-1", "orgId": "114"}),
    )
    app, _store = _exchange_app()  # default edms_exchange_rate_limit=10
    limit = app.state.settings.mcp.edms_exchange_rate_limit
    assert limit == 10
    assert app.state.settings.security.api_rate_limit == 100
    client = TestClient(app)
    headers = {"Authorization": "Bearer sed", "Origin": _ORIGIN}
    codes = [client.post("/api/auth/edms-exchange", headers=headers).status_code for _ in range(limit + 1)]
    assert codes[:limit] == [200] * limit
    assert codes[-1] == 429
    body = client.post("/api/auth/edms-exchange", headers=headers).json()
    assert body == {"detail": "Too Many Requests"}
    assert "100" not in str(body)
    assert "limit" not in str(body).lower()
    assert len(_me_calls(seen)) == limit


def test_rate_limit_other_ip_unaffected(monkeypatch: pytest.MonkeyPatch) -> None:
    from palatium_ai.presentation.middleware import rate_limit as rate_limit_mod

    seen, _real_async = _patch_httpx(
        monkeypatch,
        lambda _r: httpx.Response(200, json={"id": "user-1", "orgId": "114"}),
    )
    app, _store = _exchange_app(exchange_rate_limit=1)
    client = TestClient(app)
    headers = {"Authorization": "Bearer sed", "Origin": _ORIGIN}
    ip_box = {"ip": "10.0.0.1"}

    def _keyed(_request: object) -> str:
        return f"ip:{ip_box['ip']}"

    monkeypatch.setattr(rate_limit_mod, "_client_key", _keyed)
    assert client.post("/api/auth/edms-exchange", headers=headers).status_code == 200
    assert client.post("/api/auth/edms-exchange", headers=headers).status_code == 429
    ip_box["ip"] = "10.0.0.2"
    assert client.post("/api/auth/edms-exchange", headers=headers).status_code == 200
    assert len(_me_calls(seen)) == 2


@pytest.mark.parametrize(
    "me_body",
    (
        {"id": "u1"},
        {"id": "u1", "orgId": None},
        {"id": "u1", "orgId": ""},
        {"id": "u1", "orgId": "   "},
        {"id": "u1", "orgId": {"nested": 1}},
        {"id": None, "orgId": "114"},
        {"id": "", "orgId": "114"},
        {"id": "   ", "orgId": "114"},
        {"id": ["x"], "orgId": "114"},
    ),
)
def test_missing_identity_no_mint_no_store(monkeypatch: pytest.MonkeyPatch, me_body: dict[str, object]) -> None:
    _seen, _real_async = _patch_httpx(monkeypatch, lambda _r: httpx.Response(200, json=me_body))
    app, store = _exchange_app()
    client = TestClient(app)
    response = client.post(
        "/api/auth/edms-exchange",
        headers={"Authorization": "Bearer sed", "Origin": _ORIGIN},
    )
    assert response.status_code == 502
    body = response.json()
    assert body["detail"]["code"] == "sed_me_invalid"
    store.put.assert_not_awaited()


def test_sed_me_401_vs_403_vs_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    """Token reject / ACL / broken body must not share the same client signal."""

    def _run(status: int, json_body: object) -> object:
        _patch_httpx(monkeypatch, lambda _r: httpx.Response(status, json=json_body))
        app, store = _exchange_app()
        client = TestClient(app)
        response = client.post(
            "/api/auth/edms-exchange",
            headers={"Authorization": "Bearer sed", "Origin": _ORIGIN},
        )
        store.put.assert_not_awaited()
        return response

    unauthorized = _run(401, {"error": "bad token"})
    assert unauthorized.status_code == 401
    assert unauthorized.json()["detail"]["code"] == "sed_unauthorized"

    forbidden = _run(403, {"error": "denied"})
    assert forbidden.status_code == 403
    assert forbidden.json()["detail"]["code"] == "sed_forbidden"

    invalid = _run(200, {"id": "u1"})
    assert invalid.status_code == 502
    assert invalid.json()["detail"]["code"] == "sed_me_invalid"


def test_empty_origins_closes_exchange(monkeypatch: pytest.MonkeyPatch) -> None:
    seen, _real_async = _patch_httpx(
        monkeypatch,
        lambda _r: httpx.Response(200, json={"id": "u1", "orgId": "114"}),
    )
    app, store = _exchange_app(origins=())
    client = TestClient(app)
    response = client.post(
        "/api/auth/edms-exchange",
        headers={"Authorization": "Bearer sed", "Origin": _ORIGIN},
    )
    assert response.status_code == 403
    assert seen == []
    store.put.assert_not_awaited()


def test_settings_reads_exchange_origins_alias() -> None:
    """EDMS_EXCHANGE_ORIGINS is an MCPConfig Settings field (guard + parity use the same path)."""
    field = MCPConfig.model_fields["edms_exchange_origins"]
    assert field.validation_alias == "EDMS_EXCHANGE_ORIGINS"
    assert MCPConfig.model_fields["edms_exchange_rate_limit"].validation_alias == "EDMS_EXCHANGE_RATE_LIMIT"
    settings = _deployed_settings(edms_exchange_origins="https://next.edo.iba")
    assert settings.mcp.edms_exchange_origin_list == ("https://next.edo.iba",)


def test_numeric_org_id_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    _seen, _real_async = _patch_httpx(monkeypatch, lambda _r: httpx.Response(200, json={"id": "u1", "orgId": 114}))
    app, store = _exchange_app()
    client = TestClient(app)
    response = client.post(
        "/api/auth/edms-exchange",
        headers={"Authorization": "Bearer sed", "Origin": _ORIGIN},
    )
    assert response.status_code == 200
    assert response.json()["user"]["orgId"] == "114"
    store.put.assert_awaited()


@pytest.mark.asyncio()
async def test_exchange_and_forward_do_not_leak_markers(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from mcp_servers.edms.edms_adapter.audit import audit_safe_params, audit_tool_call
    from mcp_servers.edms.edms_adapter.auth import override_sed_auth
    from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport
    from mcp_servers.edms.edms_adapter.tools._runtime import override_transport
    from mcp_servers.edms.edms_adapter.tools.archive_document import archive_document
    from mcp_servers.edms.edms_adapter.tools.search_documents import search_documents

    calls = {"n": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, json={"id": "user-1", "orgId": "114"})
        return httpx.Response(
            500,
            json={"error": "upstream", "hint": _MARKER_SED, "refresh": _MARKER_REFRESH},
        )

    _seen, real_async = _patch_httpx(monkeypatch, handler)
    app, _store = _exchange_app()
    client = TestClient(app)
    logging.getLogger("httpx").setLevel(logging.DEBUG)
    logging.getLogger("httpcore").setLevel(logging.DEBUG)
    logging.getLogger("palatium.mcp.edms.audit").setLevel(logging.DEBUG)

    with caplog.at_level(logging.DEBUG):
        ok = client.post(
            "/api/auth/edms-exchange",
            headers={"Authorization": f"Bearer {_MARKER_SED}", "Origin": _ORIGIN},
        )
        assert ok.status_code == 200
        err = client.post(
            "/api/auth/edms-exchange",
            headers={
                "Authorization": f"Bearer {_MARKER_SED}",
                "Origin": _ORIGIN,
                "X-Refresh-Token": _MARKER_REFRESH,
            },
        )
        assert err.status_code == 503

        mcp = MCPConfig(_env_file=None, edms_sed_bearer_source="store")  # type: ignore[call-arg]
        settings = SimpleNamespace(mcp=mcp, mcp_jwt_signing_secret=lambda: "x" * 32)
        edms = MCPJsonRpcClient("http://127.0.0.1:8080/", settings, server_name="edms")  # type: ignore[arg-type]
        with bind_inbound_bearer("palatium-jwt"), bind_sed_bearer(_MARKER_SED):
            handle = user_id_var.set("alice")
            try:
                forward = edms._sed_forward_headers()
                assert forward["X-EDMS-User-Bearer"] == _MARKER_SED
            finally:
                user_id_var.reset(handle)

        # Query must not embed marker tokens: httpx INFO logs the request URL.
        # Markers are SED bearer / refreshToken (headers), not free-text search.
        poison_query = f"find docs about {_MARKER_SED} and {_MARKER_REFRESH}"
        safe = audit_safe_params({"query": poison_query, "bearer": _MARKER_SED, "document_id": "d1"})
        assert _MARKER_SED not in str(safe)
        assert _MARKER_REFRESH not in str(safe)
        assert "query_chars" in safe
        assert "query_sha16" in safe
        audit_tool_call(
            tool="search_documents",
            principal="alice",
            params={"query": poison_query, "bearer": _MARKER_SED},
            outcome="ok",
        )

        monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
        monkeypatch.delenv("EDMS_USER_BEARER", raising=False)
        # Restore real AsyncClient (patch replaces the shared httpx.AsyncClient).
        monkeypatch.setattr(auth_router.httpx, "AsyncClient", real_async)

        def sed_handler(request: httpx.Request) -> httpx.Response:
            if "search" in str(request.url) or "full-search" in str(request.url):
                return httpx.Response(200, json={"content": [], "totalElements": 0})
            return httpx.Response(200, content=b"")

        transport_client = real_async(
            transport=httpx.MockTransport(sed_handler),
            base_url="http://sed.test",
        )
        transport = EdmsTransport(
            base_url="http://sed.test",
            timeout_seconds=5.0,
            client=transport_client,
        )
        with (
            override_transport(transport),
            override_sed_auth(
                bearer=_MARKER_SED,
                actor_user_id="alice",
            ),
        ):
            await archive_document(
                document_id="33333333-3333-3333-3333-333333333333",
                idempotency_key="card-leak",
            )
            # Neutral query on the wire; markers stay in Authorization only.
            await search_documents(query="invoice Q4 archive")
        await transport_client.aclose()

    assert _MARKER_SED not in caplog.text
    assert _MARKER_REFRESH not in caplog.text
    assert _MARKER_SED not in ok.text
    assert _MARKER_SED not in err.text
    assert _MARKER_REFRESH not in err.text


def test_sed_timeout_error_body_has_no_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    real = httpx.AsyncClient

    class _Boom:
        def __init__(self, *args: object, **kwargs: object) -> None:
            self._inner = real(transport=httpx.MockTransport(lambda _r: httpx.Response(200)))

        async def __aenter__(self) -> httpx.AsyncClient:
            raise httpx.ConnectTimeout("connect timed out")

        async def __aexit__(self, *args: object) -> None:
            return None

    monkeypatch.setattr(auth_router.httpx, "AsyncClient", _Boom)
    app, store = _exchange_app()
    client = TestClient(app)
    response = client.post(
        "/api/auth/edms-exchange",
        headers={"Authorization": f"Bearer {_MARKER_SED}", "Origin": _ORIGIN},
    )
    assert response.status_code == 503
    assert _MARKER_SED not in response.text
    store.put.assert_not_awaited()
