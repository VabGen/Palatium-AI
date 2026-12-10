"""Session ownership policy — mutate path must not steal bound threads."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from pydantic import ValidationError

from palatium_ai.application.services.intent_service import IntentService
from palatium_ai.domain.content import WidgetBlock
from palatium_ai.domain.sessions.errors import SessionOwnershipError
from palatium_ai.domain.sessions.ownership import evaluate_session_access, next_session_owner


def test_evaluate_session_access_denies_foreign_owner() -> None:
    allowed = evaluate_session_access(
        owner_user_id="user-owner",
        caller_user_id="user-attacker",
        session_exists=True,
    )
    assert not allowed.allowed
    admin = evaluate_session_access(
        owner_user_id="user-owner",
        caller_user_id="ops",
        is_admin=True,
        session_exists=True,
    )
    assert admin.allowed


def test_evaluate_session_access_unowned_never_claimable() -> None:
    read = evaluate_session_access(
        owner_user_id=None,
        caller_user_id="user-a",
        session_exists=True,
    )
    assert not read.allowed
    assert read.reason == "unowned_not_readable"
    # allow_claim must not transfer residual MCP/dialog payloads to a stranger.
    mutate = evaluate_session_access(
        owner_user_id=None,
        caller_user_id="user-a",
        session_exists=True,
        allow_claim=True,
    )
    assert not mutate.allowed
    assert mutate.reason == "unowned_not_readable"
    admin = evaluate_session_access(
        owner_user_id=None,
        caller_user_id="ops",
        is_admin=True,
        session_exists=True,
    )
    assert admin.allowed


def test_evaluate_session_access_missing_thread() -> None:
    create = evaluate_session_access(
        owner_user_id=None,
        caller_user_id="user-a",
        allow_missing=True,
        session_exists=False,
    )
    assert create.allowed
    missing = evaluate_session_access(
        owner_user_id=None,
        caller_user_id="user-a",
        allow_missing=False,
        session_exists=False,
    )
    assert not missing.allowed


def test_next_session_owner_never_overwrites_bound_user() -> None:
    assert next_session_owner(existing_owner=None, incoming_user_id="u1") == "u1"
    assert next_session_owner(existing_owner="u1", incoming_user_id="u1") == "u1"
    assert next_session_owner(existing_owner="u1", incoming_user_id=None) == "u1"
    with pytest.raises(SessionOwnershipError):
        next_session_owner(existing_owner="u1", incoming_user_id="u2")


def test_widget_href_rejects_javascript_and_relative() -> None:
    ok = WidgetBlock(kind="edms_doc", ref_id="1", href="https://next.edo.iba/doc/1")
    assert ok.href == "https://next.edo.iba/doc/1"
    with pytest.raises(ValidationError):
        WidgetBlock(kind="edms_doc", ref_id="1", href="javascript:alert(1)")
    with pytest.raises(ValidationError):
        WidgetBlock(kind="edms_doc", ref_id="1", href="/internal")
    with pytest.raises(ValidationError):
        WidgetBlock(kind="edms_doc", ref_id="1", href="data:text/html,x")


def test_the_ownership_refusal_is_a_token_not_prose() -> None:
    """F29: the status is the fact of the class, the body is a closed-vocabulary token.

    ``isThreadAccessDenied`` on the web keys the «not your dialog» barrier on
    ``session_access_denied``, not on the bare 403: behind a reverse proxy the same
    status also comes from a WAF/CSRF guard that never saw the thread, and English prose
    here would make the client guess (and lie to the person about another system).
    """
    from fastapi import HTTPException

    from palatium_ai.presentation.api.refusal_reasons import REFUSAL_REASONS, SESSION_ACCESS_DENIED
    from palatium_ai.presentation.security import ownership
    from palatium_ai.presentation.security.principal import AuthPrincipal

    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                security_config=SimpleNamespace(admin_role_set=frozenset()),
            )
        )
    )
    principal = AuthPrincipal(subject="user-attacker", org_id="org-1", roles=frozenset({"user"}))

    with pytest.raises(HTTPException) as denied:
        ownership.assert_session_access(
            request=request,  # type: ignore[arg-type]
            principal=principal,
            session=SimpleNamespace(user_id="user-owner"),  # type: ignore[arg-type]
            allow_missing=True,
        )

    assert denied.value.status_code == 403
    assert denied.value.detail == SESSION_ACCESS_DENIED
    assert denied.value.detail in REFUSAL_REASONS
    assert " " not in str(denied.value.detail)


@pytest.mark.asyncio()
async def test_ensure_session_for_principal_materialises_fresh_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    """A client-minted thread gets a session row before a HITL card is minted.

    ``GET /hitl/{card_id}`` runs with ``allow_missing=False``; without the row it
    returns 404 *after* a successful mutation (attachment index/restore, memory write).
    """
    from palatium_ai.presentation.security import ownership
    from palatium_ai.presentation.security.principal import AuthPrincipal

    load = AsyncMock(return_value=None)
    monkeypatch.setattr(ownership, "load_session_for_principal", load)
    session_service = SimpleNamespace(touch_session=AsyncMock(return_value="row"))

    result = await ownership.ensure_session_for_principal(
        request=MagicMock(),
        principal=AuthPrincipal(subject="user-1", org_id="org-1", roles=frozenset({"user"})),
        session_service=session_service,  # type: ignore[arg-type]
        thread_id="thread-fresh",
        last_operation="attachment_index_requested",
    )

    assert result == "row"
    assert load.await_args is not None
    assert load.await_args.kwargs["allow_missing"] is True
    session_service.touch_session.assert_awaited_once()
    kwargs = session_service.touch_session.await_args.kwargs
    assert kwargs["thread_id"] == "thread-fresh"
    assert kwargs["user_id"] == "user-1"
    assert kwargs["context_patch"]["last_operation"] == "attachment_index_requested"
    # The tenant is stamped from the JWT so a later manager compliance export can
    # compare it; a client-minted thread would otherwise have an unknown tenant.
    assert kwargs["context_patch"]["org_id"] == "org-1"
    assert kwargs["status"] == "active"


@pytest.mark.asyncio()
async def test_ensure_session_for_principal_never_touches_denied_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ownership denial propagates and must not create or rebind a session row."""
    from fastapi import HTTPException

    from palatium_ai.presentation.api.refusal_reasons import SESSION_ACCESS_DENIED
    from palatium_ai.presentation.security import ownership
    from palatium_ai.presentation.security.principal import AuthPrincipal

    monkeypatch.setattr(
        ownership,
        "load_session_for_principal",
        AsyncMock(
            side_effect=HTTPException(
                status_code=403,
                detail=SESSION_ACCESS_DENIED,
            )
        ),
    )
    session_service = SimpleNamespace(touch_session=AsyncMock())

    with pytest.raises(HTTPException):
        await ownership.ensure_session_for_principal(
            request=MagicMock(),
            principal=AuthPrincipal(subject="user-attacker", org_id="org-1", roles=frozenset({"user"})),
            session_service=session_service,  # type: ignore[arg-type]
            thread_id="thread-secret",
            last_operation="attachment_index_requested",
        )
    session_service.touch_session.assert_not_called()


@pytest.mark.asyncio()
async def test_intent_process_rejects_foreign_thread_before_graph() -> None:
    session_service = SimpleNamespace(
        get_session=AsyncMock(
            return_value=SimpleNamespace(user_id="user-owner", thread_id="thread-secret"),
        ),
        touch_session=AsyncMock(),
        assert_thread_access=AsyncMock(side_effect=SessionOwnershipError("Not allowed")),
    )
    graph = MagicMock()
    graph.ainvoke = AsyncMock()
    service = IntentService(
        graph,  # type: ignore[arg-type]
        session_service=session_service,  # type: ignore[arg-type]
        hitl_service=MagicMock(),
    )
    with pytest.raises(SessionOwnershipError):
        await service.process(text="hi", thread_id="thread-secret", user_id="user-attacker")
    graph.ainvoke.assert_not_called()
    session_service.touch_session.assert_not_called()
