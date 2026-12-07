# tests/unit/test_edms_adapter_w4_auth_bind.py

"""W4: SED bearer bind, aud=mcp:edms actor sub, no cross-user idempotency cache."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import jwt
import pytest

from mcp_servers.edms.edms_adapter.auth import (
    override_sed_auth,
    resolve_sed_actor_user_id,
    resolve_sed_bearer,
)
from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport
from mcp_servers.edms.edms_adapter.client.write_guard import (
    ARCHIVE_IDEMPOTENCY,
    archive_idempotency_key,
)
from mcp_servers.edms.edms_adapter.tools._runtime import override_transport
from mcp_servers.edms.edms_adapter.tools.archive_document import archive_document
from mcp_servers.edms.edms_adapter.tools.get_document import get_document
from palatium_ai.core.config.mcp import MCPConfig
from palatium_ai.core.logging.context import user_id_var
from palatium_ai.core.security.inbound_bearer import bind_inbound_bearer
from palatium_ai.infrastructure.mcp.base import MCPJsonRpcClient
from palatium_ai.infrastructure.mcp.jwt_auth import issue_mcp_access_token, resolve_settings_bearer


@pytest.fixture(autouse=True)
def _clear_idempotency() -> None:
    ARCHIVE_IDEMPOTENCY.clear()


def test_archive_idempotency_key_is_actor_scoped() -> None:
    a = archive_idempotency_key(document_id="d1", idempotency_key="card", actor_user_id="u1")
    b = archive_idempotency_key(document_id="d1", idempotency_key="card", actor_user_id="u2")
    assert a != b
    assert a.startswith("archive:u1:")
    assert b.startswith("archive:u2:")


def test_resolve_sed_bearer_prefers_context_over_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EDMS_USER_BEARER", "env-tok")
    with override_sed_auth(bearer="ctx-tok", actor_user_id="alice"):
        assert resolve_sed_bearer() == "ctx-tok"
        assert resolve_sed_actor_user_id() == "alice"
    assert resolve_sed_bearer() == "env-tok"


def test_issue_mcp_token_aud_edms_and_actor_subject() -> None:
    secret = "phase3-test-secret-key-32chars!!"
    token = issue_mcp_access_token(
        server_name="edms",
        signing_secret=secret,
        subject="user-42",
    )
    claims = jwt.decode(
        token,
        secret,
        algorithms=["HS256"],
        audience="mcp:edms",
        issuer="palatium-mcp",
    )
    assert claims["aud"] == "mcp:edms"
    assert claims["sub"] == "user-42"
    assert claims["client_id"] == "user-42"


def test_resolve_settings_bearer_binds_user_id_var() -> None:
    secret = "phase3-test-secret-key-32chars!!"
    mcp = MCPConfig(_env_file=None)  # type: ignore[call-arg]
    settings = SimpleNamespace(mcp=mcp, mcp_jwt_signing_secret=lambda: secret)
    token_handle = user_id_var.set("actor-7")
    try:
        raw = resolve_settings_bearer(settings, "edms")  # type: ignore[arg-type]
    finally:
        user_id_var.reset(token_handle)
    assert raw is not None
    claims = jwt.decode(
        raw,
        secret,
        algorithms=["HS256"],
        audience="mcp:edms",
        issuer="palatium-mcp",
    )
    assert claims["sub"] == "actor-7"


def test_host_client_forwards_sed_headers_only_for_edms() -> None:
    secret = "phase3-test-secret-key-32chars!!"
    mcp = MCPConfig(
        _env_file=None,  # type: ignore[call-arg]
        edms_sed_bearer_source="inbound",
    )
    settings = SimpleNamespace(mcp=mcp, mcp_jwt_signing_secret=lambda: secret)
    edms = MCPJsonRpcClient(
        "http://127.0.0.1:8080/",
        settings,  # type: ignore[arg-type]
        server_name="edms",
    )
    other = MCPJsonRpcClient(
        "http://127.0.0.1:8081/",
        settings,  # type: ignore[arg-type]
        server_name="analytics",
    )
    with bind_inbound_bearer("sed-user-jwt"):
        user_handle = user_id_var.set("alice")
        try:
            forward = edms._sed_forward_headers()
            assert forward["X-EDMS-User-Bearer"] == "sed-user-jwt"
            assert forward["X-EDMS-Actor-User-Id"] == "alice"
            assert other._sed_forward_headers() == {}
        finally:
            user_id_var.reset(user_handle)


def test_host_forwards_store_sed_bearer_not_inbound_palatium() -> None:
    """ADR 0031: store/smoke SED bearer ≠ Palatium inbound JWT."""
    from palatium_ai.core.security.sed_bearer_context import bind_sed_bearer

    secret = "phase3-test-secret-key-32chars!!"
    mcp = MCPConfig(
        _env_file=None,  # type: ignore[call-arg]
        edms_sed_bearer_source="store",
    )
    settings = SimpleNamespace(mcp=mcp, mcp_jwt_signing_secret=lambda: secret)
    edms = MCPJsonRpcClient(
        "http://127.0.0.1:8080/",
        settings,  # type: ignore[arg-type]
        server_name="edms",
    )
    with bind_inbound_bearer("palatium-jwt-not-for-sed"), bind_sed_bearer("kancler-access"):
        user_handle = user_id_var.set("alice")
        try:
            forward = edms._sed_forward_headers()
            assert forward["X-EDMS-User-Bearer"] == "kancler-access"
            assert forward["X-EDMS-Actor-User-Id"] == "alice"
        finally:
            user_id_var.reset(user_handle)


@pytest.mark.asyncio()
async def test_live_get_uses_context_bearer_not_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.setenv("EDMS_USER_BEARER", "env-should-not-win")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("Authorization", "")
        seen.append(auth)
        return httpx.Response(
            200,
            json={"id": "11111111-1111-1111-1111-111111111111", "shortSummary": "Ok"},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    with override_transport(transport), override_sed_auth(bearer="ctx-bearer"):
        result = await get_document(document_id="11111111-1111-1111-1111-111111111111")
    await client.aclose()
    assert result.get("error") is not True
    assert seen == ["Bearer ctx-bearer"]


@pytest.mark.asyncio()
async def test_archive_idempotency_does_not_cross_users(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EDMS_BASE_URL", "http://sed.test")
    monkeypatch.delenv("EDMS_USER_BEARER", raising=False)
    puts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal puts
        puts += 1
        return httpx.Response(200, content=b"")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://sed.test")
    transport = EdmsTransport(base_url="http://sed.test", timeout_seconds=5.0, client=client)
    doc = "33333333-3333-3333-3333-333333333333"
    with override_transport(transport):
        with override_sed_auth(bearer="tok-a", actor_user_id="alice"):
            first = await archive_document(document_id=doc, idempotency_key="card-9")
        with override_sed_auth(bearer="tok-b", actor_user_id="bob"):
            second = await archive_document(document_id=doc, idempotency_key="card-9")
    await client.aclose()
    assert first["effect_applied"] is True
    assert second.get("idempotent_replay") is not True
    assert second["effect_applied"] is True
    assert puts == 2
