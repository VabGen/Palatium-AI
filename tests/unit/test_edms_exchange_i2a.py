"""I2a: exchange fence, tokenId, subject rate limit, MCP jti resolution."""

from __future__ import annotations

import base64
import json
import logging
import time

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import jwt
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
from palatium_ai.infrastructure.security.sed_bearer_store import SedBearerStore
from palatium_ai.presentation.api.routers import auth as auth_router
from palatium_ai.presentation.middleware.auth import AuthMiddleware
from palatium_ai.presentation.middleware.edms_exchange_origin import EdmsExchangeOriginMiddleware
from palatium_ai.presentation.middleware.rate_limit import FixedWindowCounter, RateLimitMiddleware
from palatium_ai.presentation.security.jwt import JwtTokenService
from tests.unit.test_sed_bearer_store_i2a import _MemRedis

_ORIGIN = "https://next.edo.iba"
_MARKER = "MARKER_SED_BEARER_i2a_do_not_log_xyz"


def _sed_jwt(*, exp_delta: int = 600) -> str:
    now = int(time.time())
    seg = base64.urlsafe_b64encode(json.dumps({"exp": now + exp_delta}).encode()).decode().rstrip("=")
    return f"h.{seg}.s"


def _security() -> SecurityConfig:
    return SecurityConfig(
        _env_file=None,  # type: ignore[call-arg]
        jwt_secret="phase3-test-secret-key-32chars!!",
        jwt_algorithm="HS256",
        auth_enabled=True,
        cors_origins=_ORIGIN,
    )


def _mcp(**kwargs: object) -> MCPConfig:
    values: dict[str, object] = {
        "edms_base_url": "https://edms.test",
        "edms_tls_verify": False,
        "edms_exchange_ttl_seconds": 600,
        "edms_sed_bearer_source": "store",
        "edms_sed_bearer_ttl_cap": 900,
        "edms_forward_inbound_bearer": False,
        "edms_user_bearer": None,
        "edms_exchange_origins": _ORIGIN,
        "edms_exchange_subject_rate_limit": 10,
        "edms_exchange_subject_rate_limit_window_seconds": 60,
    }
    values.update(kwargs)
    return MCPConfig(_env_file=None, **values)  # type: ignore[call-arg, arg-type]


def _patch_httpx(monkeypatch: pytest.MonkeyPatch, handler: object) -> list[httpx.Request]:
    seen: list[httpx.Request] = []
    real = httpx.AsyncClient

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
    return seen


def _me_calls(seen: list[httpx.Request]) -> list[httpx.Request]:
    """Only the exchange's ``employee/me`` calls.

    The handler also issues a documented best-effort ``employee/{id}`` chrome
    fetch for the Settings card; it must not change these call-count assertions.
    """
    return [request for request in seen if request.url.path.endswith("/api/employee/me")]


def _app(*, store: SedBearerStore | AsyncMock, subject_limit: int = 10) -> tuple[FastAPI, JwtTokenService]:
    security = _security()
    tokens = JwtTokenService(security)
    app = FastAPI()
    app.state.settings = SimpleNamespace(
        mcp=_mcp(),
        app=SimpleNamespace(environment="development"),
        security=security,
    )
    app.state.token_service = tokens
    app.state.resources = SimpleNamespace(sed_bearer_store=store)
    app.state.edms_exchange_subject_limiter = FixedWindowCounter(
        limit=subject_limit,
        window_seconds=60,
    )
    app.include_router(auth_router.router, prefix="/api/auth")
    app.add_middleware(
        RateLimitMiddleware,
        limit=100,
        window_seconds=60,
        path_prefixes=(RateLimitMiddleware.EXCHANGE_PATH,),
    )
    app.add_middleware(EdmsExchangeOriginMiddleware, allowed_origins=(_ORIGIN,))
    app.add_middleware(AuthMiddleware, security=security, token_service=tokens)
    return app, tokens


def test_deployed_ttl_cap_guard() -> None:
    with pytest.raises(ValidationError, match="EDMS_SED_BEARER_TTL_CAP"):
        Settings(
            app=AppConfig(environment="production"),
            memory=MemoryConfig(backend="postgres"),
            security=_security(),
            mcp=_mcp(edms_sed_bearer_ttl_cap=0),
        )
    with pytest.raises(ValidationError, match="EDMS_SED_BEARER_TTL_CAP"):
        Settings(
            app=AppConfig(environment="staging"),
            memory=MemoryConfig(backend="postgres"),
            security=_security(),
            mcp=_mcp(edms_sed_bearer_ttl_cap=3601),
        )


def test_fence_actor_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _patch_httpx(
        monkeypatch,
        lambda _r: httpx.Response(200, json={"id": "bob", "orgId": "114"}),
    )
    store = AsyncMock()
    store.put = AsyncMock()
    app, tokens = _app(store=store)
    alice, _ = tokens.issue_dev_token(subject="alice", org_id="114", ttl_seconds=600)
    client = TestClient(app)
    response = client.post(
        "/api/auth/edms-exchange",
        headers={"Authorization": f"Bearer {_sed_jwt()}", "Origin": _ORIGIN},
        json={"accessToken": alice},
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "sed_actor_mismatch"
    assert len(_me_calls(seen)) == 1
    store.put.assert_not_awaited()


def test_invalid_access_token_skips_fence(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_httpx(monkeypatch, lambda _r: httpx.Response(200, json={"id": "bob", "orgId": "114"}))
    store = AsyncMock()
    store.put = AsyncMock()
    store.delete = AsyncMock()
    app, _tokens = _app(store=store)
    client = TestClient(app)
    response = client.post(
        "/api/auth/edms-exchange",
        headers={"Authorization": f"Bearer {_sed_jwt()}", "Origin": _ORIGIN},
        json={"accessToken": "not-a-jwt"},
    )
    assert response.status_code == 200, response.text
    store.put.assert_awaited()


def test_token_id_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _patch_httpx(
        monkeypatch,
        lambda _r: httpx.Response(200, json={"id": "user-1", "orgId": "114"}),
    )
    store = AsyncMock()
    store.put = AsyncMock()
    app, _tokens = _app(store=store)
    client = TestClient(app)
    response = client.post(
        "/api/auth/edms-exchange",
        headers={"Authorization": f"Bearer {_sed_jwt()}", "Origin": _ORIGIN},
        json={"tokenId": "other-user"},
    )
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "sed_token_mismatch"
    assert len(_me_calls(seen)) == 1
    store.put.assert_not_awaited()


def test_expired_sed_no_store(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_httpx(monkeypatch, lambda _r: httpx.Response(200, json={"id": "user-1", "orgId": "114"}))
    store = AsyncMock()
    store.put = AsyncMock()
    app, _tokens = _app(store=store)
    client = TestClient(app)
    response = client.post(
        "/api/auth/edms-exchange",
        headers={"Authorization": f"Bearer {_sed_jwt(exp_delta=-10)}", "Origin": _ORIGIN},
    )
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "sed_unauthorized"
    store.put.assert_not_awaited()


def test_palatium_session_never_outlives_the_sed_binding(monkeypatch: pytest.MonkeyPatch) -> None:
    """401 обязан наступать не позже смерти Redis-привязки, иначе обмена не будет.

    Exchange TTL здесь 600, а Канцлер-токен живёт ещё 120 с: сессия должна получить
    min(600, 120), иначе Palatium JWT переживёт привязку и инструменты молча останутся
    без SED bearer (``sed_token_missing`` без 401 → без re-exchange).
    """
    _patch_httpx(monkeypatch, lambda _r: httpx.Response(200, json={"id": "user-1", "orgId": "114"}))
    store = AsyncMock()
    store.put = AsyncMock()
    store.delete = AsyncMock()
    app, _tokens = _app(store=store)
    client = TestClient(app)
    response = client.post(
        "/api/auth/edms-exchange",
        headers={"Authorization": f"Bearer {_sed_jwt(exp_delta=120)}", "Origin": _ORIGIN},
    )
    assert response.status_code == 200
    body = response.json()
    claims = jwt.decode(body["access_token"], options={"verify_signature": False})
    ttl = int(claims["exp"]) - int(claims["iat"])
    assert ttl <= 120
    assert body["expires_in"] == ttl
    assert store.put.await_args.kwargs["ttl_seconds"] <= 120


def test_subject_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _patch_httpx(
        monkeypatch,
        lambda _r: httpx.Response(200, json={"id": "user-1", "orgId": "114"}),
    )
    store = AsyncMock()
    store.put = AsyncMock()
    store.delete = AsyncMock()
    app, _tokens = _app(store=store, subject_limit=2)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {_sed_jwt()}", "Origin": _ORIGIN}
    assert client.post("/api/auth/edms-exchange", headers=headers).status_code == 200
    assert client.post("/api/auth/edms-exchange", headers=headers).status_code == 200
    third = client.post("/api/auth/edms-exchange", headers=headers)
    assert third.status_code == 429
    assert len(_me_calls(seen)) == 3  # IP allows; me called; subject RL after me
    assert store.put.await_count == 2


def test_reexchange_deletes_old_jti_after_put(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_httpx(monkeypatch, lambda _r: httpx.Response(200, json={"id": "user-1", "orgId": "114"}))
    store = AsyncMock()
    store.put = AsyncMock()
    store.delete = AsyncMock()
    app, tokens = _app(store=store)
    prior, _ = tokens.issue_dev_token(subject="user-1", org_id="114", ttl_seconds=600)
    prior_jti = jwt.decode(prior, options={"verify_signature": False})["jti"]
    client = TestClient(app)
    response = client.post(
        "/api/auth/edms-exchange",
        headers={"Authorization": f"Bearer {_sed_jwt()}", "Origin": _ORIGIN},
        json={"accessToken": prior},
    )
    assert response.status_code == 200
    store.put.assert_awaited()
    store.delete.assert_awaited()
    assert store.delete.await_args.kwargs["jti"] == prior_jti
    assert store.put.await_count == 1
    names = [name for name, _args, _kwargs in store.mock_calls]
    assert names.index("put") < names.index("delete")


def test_reexchange_keeps_old_jti_when_put_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_httpx(monkeypatch, lambda _r: httpx.Response(200, json={"id": "user-1", "orgId": "114"}))
    store = AsyncMock()
    store.put = AsyncMock(side_effect=RuntimeError("redis unavailable"))
    store.delete = AsyncMock()
    app, tokens = _app(store=store)
    prior, _ = tokens.issue_dev_token(subject="user-1", org_id="114", ttl_seconds=600)
    client = TestClient(app, raise_server_exceptions=False)
    response = client.post(
        "/api/auth/edms-exchange",
        headers={"Authorization": f"Bearer {_sed_jwt()}", "Origin": _ORIGIN},
        json={"accessToken": prior},
    )
    assert response.status_code == 500
    store.put.assert_awaited()
    store.delete.assert_not_awaited()


def test_six_primary_exchanges_leave_five_index_consistent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Invalid Palatium JWT skips fence (primary path); session cap still holds."""
    _patch_httpx(monkeypatch, lambda _r: httpx.Response(200, json={"id": "user-1", "orgId": "114"}))
    redis = _MemRedis()
    store = SedBearerStore(redis, max_sessions=5)  # type: ignore[arg-type]
    app, _tokens = _app(store=store, subject_limit=20)
    client = TestClient(app)
    headers = {
        "Authorization": f"Bearer {_sed_jwt()}",
        "Origin": _ORIGIN,
    }
    minted: list[str] = []
    for _ in range(6):
        response = client.post(
            "/api/auth/edms-exchange",
            headers=headers,
            json={"accessToken": "not-a-jwt"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        minted.append(jwt.decode(body["access_token"], options={"verify_signature": False})["jti"])

    idx = SedBearerStore.index_key(subject="user-1")
    members = sorted(redis.zsets[idx].items(), key=lambda item: item[1])
    member_ids = [member for member, _score in members]
    assert member_ids == minted[1:]
    assert len(member_ids) == 5
    assert SedBearerStore.value_key(subject="user-1", jti=minted[0]) not in redis.kv
    for jti in minted[1:]:
        assert SedBearerStore.value_key(subject="user-1", jti=jti) in redis.kv


def test_mcp_forward_requires_jti_binding() -> None:
    mcp = MCPConfig(_env_file=None, edms_sed_bearer_source="store")  # type: ignore[call-arg]
    settings = SimpleNamespace(mcp=mcp, mcp_jwt_signing_secret=lambda: "x" * 32)
    edms = MCPJsonRpcClient("http://127.0.0.1:8080/", settings, server_name="edms")  # type: ignore[arg-type]
    with bind_inbound_bearer("palatium"), bind_sed_bearer(_MARKER):
        handle = user_id_var.set("alice")
        try:
            forward = edms._sed_forward_headers()
            assert forward["X-EDMS-User-Bearer"] == _MARKER
        finally:
            user_id_var.reset(handle)


@pytest.mark.asyncio()
async def test_middleware_store_get_uses_jti() -> None:
    from starlette.requests import Request

    from palatium_ai.presentation.middleware import auth as auth_mw

    store = SedBearerStore(_MemRedis())  # type: ignore[arg-type]
    await store.put(subject="alice", jti="j-ok", sed_bearer="right", ttl_seconds=60)
    await store.put(subject="alice", jti="j-other", sed_bearer="wrong", ttl_seconds=60)
    security = _security()
    tokens = JwtTokenService(security)
    app = FastAPI()
    app.state.settings = SimpleNamespace(mcp=_mcp())
    app.state.resources = SimpleNamespace(sed_bearer_store=store)
    token, _ = tokens.issue_dev_token(subject="alice", org_id="1", ttl_seconds=600)
    # Force known jti by verifying minted token
    principal = tokens.verify_bearer(token)
    assert principal.token_id
    await store.put(subject="alice", jti=principal.token_id, sed_bearer="bound", ttl_seconds=60)
    scope = {
        "type": "http",
        "app": app,
        "method": "GET",
        "path": "/api/x",
        "headers": [],
        "client": ("127.0.0.1", 0),
    }
    request = Request(scope)
    got = await auth_mw._resolve_sed_bearer(request, principal)
    assert got == "bound"
    no_jti = SimpleNamespace(subject="alice", token_id=None)
    assert await auth_mw._resolve_sed_bearer(request, no_jti) is None  # type: ignore[arg-type]


def test_leak_gate_store_keys(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    _patch_httpx(monkeypatch, lambda _r: httpx.Response(200, json={"id": "user-1", "orgId": "114"}))
    redis = _MemRedis()
    store = SedBearerStore(redis)  # type: ignore[arg-type]
    app, _tokens = _app(store=store)
    client = TestClient(app)
    with caplog.at_level(logging.DEBUG):
        response = client.post(
            "/api/auth/edms-exchange",
            headers={"Authorization": f"Bearer {_MARKER}", "Origin": _ORIGIN},
            json={},
        )
    # Opaque non-JWT → TTL cap allows put; marker must not appear in logs/keys
    assert response.status_code in {200, 401}
    blob = caplog.text + str(list(redis.kv.keys())) + str(list(redis.zsets.keys()))
    assert _MARKER not in blob
