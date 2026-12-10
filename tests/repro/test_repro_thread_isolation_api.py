"""REPRO — thread isolation for a *second* authenticated user (API layer).

One ``thread_id``, two principals. Every read of the thread and every mutation of it
must answer 403 (or 404 for an unknown thread) to the stranger — never 200 with data.

This file is a draft/repro: it wires the real ``SessionService`` (real ownership
policy in ``domain/sessions/ownership.py``) over a tiny in-memory store, so it needs
no database. ``GET /{thread_id}/turns`` is the documented exception: a thread with no
session row is a client-minted thread, and it answers an empty list (see the last test).

Run:

    uv run pytest tests/repro/test_repro_thread_isolation_api.py -q

Checkpoints: there is **no** HTTP surface for LangGraph checkpoints (grep
``checkpoint`` in ``presentation/`` returns nothing), so a stranger cannot read them
over the API at all. ``test_no_checkpoint_endpoint_is_exposed`` pins that fact: if a
route is added later it fails and forces an ownership test to be written with it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import SecretStr

from palatium_ai.application.services.intent_service import IntentService
from palatium_ai.application.services.session_service import SessionService
from palatium_ai.core.config.security import SecurityConfig
from palatium_ai.domain.sessions.models import SessionRecord
from palatium_ai.presentation.api.routers import (
    intents as intents_router,
    sessions as sessions_router,
)
from palatium_ai.presentation.security.principal import AuthPrincipal

OWNER = "user-a"
STRANGER = "user-b"
THREAD = "thread-shared"

_READ_PATHS = (
    f"/api/sessions/{THREAD}",
    f"/api/sessions/{THREAD}/turns",
    f"/api/sessions/{THREAD}/timeline",
    f"/api/sessions/{THREAD}/mcp-tool-calls",
)


class _Store:
    """Only what ``SessionService`` touches on the reject path."""

    def __init__(self) -> None:
        now = datetime.now(UTC)
        self._sessions: dict[str, SessionRecord] = {
            THREAD: SessionRecord(
                id=uuid4(),
                thread_id=THREAD,
                user_id=OWNER,
                status="active",
                context={},
                created_at=now,
                updated_at=now,
            )
        }

    async def get_by_thread_id(self, *, thread_id: str) -> object | None:
        return self._sessions.get(thread_id)

    async def list_sessions(self, **_kwargs: object) -> list[object]:
        return []

    async def touch_session(self, **_kwargs: object) -> object:
        raise AssertionError("a foreign thread must never be created or rebound")

    async def set_title(self, **_kwargs: object) -> object:
        raise AssertionError("a foreign thread title must never be written")

    async def set_status(self, **_kwargs: object) -> object:
        raise AssertionError("a foreign thread status must never be written")

    async def set_project_id(self, **_kwargs: object) -> object:
        raise AssertionError("a foreign thread pin must never be written")


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    session_service = SessionService(_Store())  # type: ignore[arg-type]
    timeline = SimpleNamespace(
        list_dialog_turns=AsyncMock(return_value=[]),
        list_mcp_tool_calls=AsyncMock(return_value=[]),
        load_timeline=AsyncMock(side_effect=AssertionError("foreign timeline read")),
        truncate_dialog_turns=AsyncMock(side_effect=AssertionError("foreign rewind")),
    )
    intent_service = IntentService(  # real ownership gate, graph never reached
        MagicMock(),
        session_service=session_service,
        hitl_service=MagicMock(),
    )
    resources = SimpleNamespace(
        session_service=session_service,
        session_timeline_service=timeline,
        project_service=None,
        intent_service=intent_service,
    )
    monkeypatch.setattr(sessions_router, "get_app_resources", lambda _app: resources)
    monkeypatch.setattr(intents_router, "get_app_resources", lambda _app: resources)

    def _principal(request: Request, call_next):  # type: ignore[no-untyped-def]
        request.state.principal = AuthPrincipal(
            subject=request.headers.get("x-test-user", OWNER),
            org_id="org-1",
            roles=frozenset(),
        )
        return call_next(request)

    app = FastAPI()
    app.state.security_config = SecurityConfig(
        auth_enabled=True,
        jwt_algorithm="HS256",
        jwt_secret=SecretStr("thread-isolation-repro-secret-32ch"),
        jwks_url=None,
        cors_origins="http://127.0.0.1:8000",
        api_rate_limit=100,
        api_rate_limit_window_seconds=60,
        admin_roles="admin",
        hitl_signing_secret=SecretStr("thread-isolation-repro-hitl-32ch!!"),
    )
    app.include_router(sessions_router.router, prefix="/api/sessions")
    app.include_router(intents_router.router, prefix="/api/intents")
    app.middleware("http")(_principal)
    return TestClient(app)


def test_owner_can_read_own_thread(client: TestClient) -> None:
    """Control: the same calls succeed for the owner (proves 403 is about identity)."""
    headers = {"x-test-user": OWNER}
    assert client.get(f"/api/sessions/{THREAD}", headers=headers).status_code == 200
    assert client.get(f"/api/sessions/{THREAD}/turns", headers=headers).status_code == 200
    assert client.get(f"/api/sessions/{THREAD}/mcp-tool-calls", headers=headers).status_code == 200


@pytest.mark.parametrize("path", _READ_PATHS)
def test_stranger_cannot_read_thread(client: TestClient, path: str) -> None:
    response = client.get(path, headers={"x-test-user": STRANGER})
    assert response.status_code == 403, response.text
    assert THREAD not in response.text or "not found" in response.text.lower()


def test_the_read_refusal_body_is_the_machine_token(client: TestClient) -> None:
    """The barrier is drawn by the token, not by the bare 403 (F29).

    Behind a reverse proxy the same 403 also comes from the WAF/CSRF guard, so the web
    keys «the server closed access to this dialog» on ``session_access_denied``; a prose
    body here would make that screen a guess (and a false statement about the proxy).
    """
    response = client.get(f"/api/sessions/{THREAD}/turns", headers={"x-test-user": STRANGER})
    assert response.status_code == 403, response.text
    assert response.json() == {"detail": "session_access_denied"}


def test_stranger_cannot_patch_thread(client: TestClient) -> None:
    response = client.patch(
        f"/api/sessions/{THREAD}",
        json={"title": "stolen"},
        headers={"x-test-user": STRANGER},
    )
    assert response.status_code == 403, response.text


def test_stranger_cannot_truncate_transcript(client: TestClient) -> None:
    response = client.post(
        f"/api/sessions/{THREAD}/turns/truncate",
        json={"keep": 0},
        headers={"x-test-user": STRANGER},
    )
    assert response.status_code == 403, response.text


def test_stranger_cannot_continue_thread_through_classify(client: TestClient) -> None:
    """A turn is a write (session touch + graph run); it must be refused before the graph."""
    response = client.post(
        "/api/intents/classify",
        json={"text": "привет", "thread_id": THREAD},
        headers={"x-test-user": STRANGER},
    )
    assert response.status_code == 403, response.text


def test_turns_of_missing_thread_are_empty_not_leaked(client: TestClient) -> None:
    """Documented exception: a client-minted thread with no row answers [] for anyone.

    This is safe only while turns cannot exist without a session row (the writer creates
    the row first). It is pinned here so a change in that ordering is caught.
    """
    response = client.get(
        "/api/sessions/thread-never-created/turns",
        headers={"x-test-user": STRANGER},
    )
    assert response.status_code == 200
    assert response.json() == {"items": [], "limit": 20, "count": 0} or response.json()["items"] == []


def test_no_checkpoint_endpoint_is_exposed(client: TestClient) -> None:
    """Checkpoints have no HTTP surface; adding one requires an ownership test here."""
    checkpoint_paths = [
        getattr(route, "path", "") for route in client.app.routes if "checkpoint" in getattr(route, "path", "").lower()
    ]
    assert checkpoint_paths == [], checkpoint_paths
