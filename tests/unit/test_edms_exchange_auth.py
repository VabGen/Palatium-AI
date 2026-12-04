"""ADR 0031: edms-exchange + SED bearer store + MCP forward source."""

from __future__ import annotations

import base64
import json
import time

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import jwt
import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from palatium_ai.core.config.mcp import MCPConfig
from palatium_ai.core.config.security import SecurityConfig
from palatium_ai.core.logging.context import user_id_var
from palatium_ai.core.security.inbound_bearer import bind_inbound_bearer
from palatium_ai.core.security.sed_bearer_context import bind_sed_bearer
from palatium_ai.infrastructure.mcp.base import MCPJsonRpcClient
from palatium_ai.infrastructure.security.sed_bearer_store import SedBearerStore, sed_exp_ttl_cap
from palatium_ai.presentation.api.routers import auth as auth_router
from palatium_ai.presentation.middleware.auth import AuthMiddleware
from palatium_ai.presentation.security.jwt import JwtTokenService


def _security() -> SecurityConfig:
    return SecurityConfig(
        _env_file=None,  # type: ignore[call-arg]
        jwt_secret="phase3-test-secret-key-32chars!!",
        jwt_algorithm="HS256",
        auth_enabled=True,
    )


@pytest.mark.asyncio()
async def test_sed_bearer_store_roundtrip() -> None:
    from tests.unit.test_sed_bearer_store_i2a import _MemRedis

    store = SedBearerStore(_MemRedis())  # type: ignore[arg-type]
    await store.put(subject="u-1", jti="jti-1", sed_bearer="kancler-access", ttl_seconds=60)
    assert await store.get(subject="u-1", jti="jti-1") == "kancler-access"
    await store.delete(subject="u-1", jti="jti-1")
    assert await store.get(subject="u-1", jti="jti-1") is None


def test_sed_exp_ttl_cap_respects_exp() -> None:
    now = 1_700_000_000
    payload = {"exp": now + 120}
    seg = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    token = f"h.{seg}.s"
    assert sed_exp_ttl_cap(token, fallback_ttl=1800, now=now) == 120
    assert sed_exp_ttl_cap(token, fallback_ttl=60, now=now) == 60
    expired = {"exp": now - 1}
    seg_e = base64.urlsafe_b64encode(json.dumps(expired).encode()).decode().rstrip("=")
    assert sed_exp_ttl_cap(f"h.{seg_e}.s", fallback_ttl=900, now=now) == 0


def test_exchange_endpoint_mints_and_stores(monkeypatch: pytest.MonkeyPatch) -> None:
    security = _security()
    tokens = JwtTokenService(security)
    store = AsyncMock()
    store.put = AsyncMock()

    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={
                "id": "user-1",
                "orgId": "114",
                "lastName": "Хомиченок",
                "firstName": "Андрей",
                "middleName": "Викторович",
            },
        )
    )
    real_async_client = httpx.AsyncClient

    class _FakeAsyncClient:
        def __init__(self, *args: object, **kwargs: object) -> None:
            self._inner = real_async_client(transport=transport)

        async def __aenter__(self) -> httpx.AsyncClient:
            return self._inner

        async def __aexit__(self, *args: object) -> None:
            await self._inner.aclose()

    monkeypatch.setattr(auth_router.httpx, "AsyncClient", _FakeAsyncClient)

    app = FastAPI()
    app.state.settings = SimpleNamespace(
        mcp=MCPConfig(
            _env_file=None,  # type: ignore[call-arg]
            edms_base_url="https://edms.test",
            edms_tls_verify=False,
            edms_exchange_ttl_seconds=600,
            edms_sed_bearer_source="store",
            edms_sed_bearer_ttl_cap=900,
        ),
        app=SimpleNamespace(environment="development"),
        security=security,
    )
    app.state.token_service = tokens
    app.state.resources = SimpleNamespace(sed_bearer_store=store)
    app.include_router(auth_router.router, prefix="/api/auth")
    app.add_middleware(AuthMiddleware, security=security, token_service=tokens)

    client = TestClient(app)
    # Non-expired SED JWT shape so TTL cap allows store.put
    now = int(time.time())
    sed_payload = base64.urlsafe_b64encode(json.dumps({"exp": now + 600}).encode()).decode().rstrip("=")
    sed = f"h.{sed_payload}.s"
    response = client.post(
        "/api/auth/edms-exchange",
        headers={"Authorization": f"Bearer {sed}"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["user"]["id"] == "user-1"
    assert body["user"]["orgId"] == "114"
    assert body["user"]["displayName"] == "Хомиченок А.В."
    assert body["user"]["firstName"] == "Андрей"
    assert body["user"]["avatarUrl"] == "/api/auth/edms-me-avatar"
    claims = jwt.decode(
        body["access_token"],
        "phase3-test-secret-key-32chars!!",
        algorithms=["HS256"],
        options={"require": ["exp", "sub", "jti"]},
    )
    assert claims["sub"] == "user-1"
    assert claims["org_id"] == "114"
    assert isinstance(claims["jti"], str)
    assert claims["jti"]
    assert "displayName" not in claims
    store.put.assert_awaited()


def test_edms_me_avatar_proxies_sed_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    security = _security()
    tokens = JwtTokenService(security)
    access, _ = tokens.issue_dev_token(subject="user-1", org_id="114", roles=(), ttl_seconds=600)

    def _handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/employee/user-1/avatar_small"
        assert request.headers.get("Authorization") == "Bearer kancler-access"
        return httpx.Response(200, content=b"\xff\xd8fake", headers={"content-type": "image/jpeg"})

    transport = httpx.MockTransport(_handler)
    real_async_client = httpx.AsyncClient

    class _FakeAsyncClient:
        def __init__(self, *args: object, **kwargs: object) -> None:
            self._inner = real_async_client(transport=transport)

        async def __aenter__(self) -> httpx.AsyncClient:
            return self._inner

        async def __aexit__(self, *args: object) -> None:
            await self._inner.aclose()

    monkeypatch.setattr(auth_router.httpx, "AsyncClient", _FakeAsyncClient)

    store = AsyncMock()
    store.get = AsyncMock(return_value="kancler-access")

    app = FastAPI()
    app.state.settings = SimpleNamespace(
        mcp=MCPConfig(
            _env_file=None,  # type: ignore[call-arg]
            edms_base_url="https://edms.test",
            edms_tls_verify=False,
            edms_sed_bearer_source="store",
            timeout_seconds=5,
        ),
        app=SimpleNamespace(environment="development"),
        security=security,
    )
    app.state.token_service = tokens
    app.state.resources = SimpleNamespace(sed_bearer_store=store)
    app.include_router(auth_router.router, prefix="/api/auth")
    app.add_middleware(AuthMiddleware, security=security, token_service=tokens)

    client = TestClient(app)
    response = client.get(
        "/api/auth/edms-me-avatar",
        headers={"Authorization": f"Bearer {access}"},
    )
    assert response.status_code == 200, response.text
    assert response.content == b"\xff\xd8fake"
    assert response.headers["content-type"].startswith("image/jpeg")


def test_mcp_forward_uses_sed_context_not_inbound() -> None:
    mcp = MCPConfig(_env_file=None, edms_sed_bearer_source="store")  # type: ignore[call-arg]
    settings = SimpleNamespace(mcp=mcp, mcp_jwt_signing_secret=lambda: "x" * 32)
    edms = MCPJsonRpcClient("http://127.0.0.1:8080/", settings, server_name="edms")  # type: ignore[arg-type]
    with bind_inbound_bearer("palatium-jwt"), bind_sed_bearer("kancler-access"):
        handle = user_id_var.set("alice")
        try:
            forward = edms._sed_forward_headers()
            assert forward["X-EDMS-User-Bearer"] == "kancler-access"
        finally:
            user_id_var.reset(handle)


def test_mcp_config_has_no_kancler_hmac_secret_field() -> None:
    """ADR 0031: Palatium never loads Канцлер HS256 shared secret."""
    fields = set(MCPConfig.model_fields)
    assert "token_secret" not in fields
    assert "kancler_jwt_secret" not in fields
    assert "edms_jwt_secret" not in fields
    assert "security_jwt_token_secret_key" not in fields


def test_exchange_endpoint_sed_401(monkeypatch: pytest.MonkeyPatch) -> None:
    security = _security()
    tokens = JwtTokenService(security)
    transport = httpx.MockTransport(lambda request: httpx.Response(401, json={"error": "bad"}))
    real_async_client = httpx.AsyncClient

    class _FakeAsyncClient:
        def __init__(self, *args: object, **kwargs: object) -> None:
            self._inner = real_async_client(transport=transport)

        async def __aenter__(self) -> httpx.AsyncClient:
            return self._inner

        async def __aexit__(self, *args: object) -> None:
            await self._inner.aclose()

    monkeypatch.setattr(auth_router.httpx, "AsyncClient", _FakeAsyncClient)

    app = FastAPI()
    app.state.settings = SimpleNamespace(
        mcp=MCPConfig(
            _env_file=None,  # type: ignore[call-arg]
            edms_base_url="https://edms.test",
            edms_tls_verify=False,
            edms_exchange_ttl_seconds=600,
            edms_sed_bearer_source="store",
        ),
        app=SimpleNamespace(environment="development"),
        security=security,
    )
    app.state.token_service = tokens
    app.state.resources = SimpleNamespace(sed_bearer_store=AsyncMock())
    app.include_router(auth_router.router, prefix="/api/auth")
    app.add_middleware(AuthMiddleware, security=security, token_service=tokens)

    client = TestClient(app)
    response = client.post(
        "/api/auth/edms-exchange",
        headers={"Authorization": "Bearer expired-kancler"},
    )
    assert response.status_code == 401


def test_exchange_endpoint_missing_base_url() -> None:
    security = _security()
    tokens = JwtTokenService(security)
    app = FastAPI()
    app.state.settings = SimpleNamespace(
        mcp=MCPConfig(
            _env_file=None,  # type: ignore[call-arg]
            edms_base_url="",
            edms_sed_bearer_source="store",
        ),
        app=SimpleNamespace(environment="development"),
        security=security,
    )
    app.state.token_service = tokens
    app.state.resources = SimpleNamespace(sed_bearer_store=AsyncMock())
    app.include_router(auth_router.router, prefix="/api/auth")
    app.add_middleware(AuthMiddleware, security=security, token_service=tokens)

    client = TestClient(app)
    response = client.post(
        "/api/auth/edms-exchange",
        headers={"Authorization": "Bearer kancler-access"},
    )
    assert response.status_code == 503
