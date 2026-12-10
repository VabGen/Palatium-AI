# src/palatium_ai/presentation/security/ownership.py

"""Session / HITL ownership checks."""

from __future__ import annotations

from typing import TYPE_CHECKING

import structlog

from fastapi import HTTPException, status

from palatium_ai.domain.sessions.context_privacy import session_tenant
from palatium_ai.domain.sessions.models import SessionRecord
from palatium_ai.domain.sessions.ownership import evaluate_org_access, evaluate_session_access
from palatium_ai.presentation.api.refusal_reasons import SESSION_ACCESS_DENIED
from palatium_ai.presentation.security.deps import principal_is_admin
from palatium_ai.presentation.security.principal import AuthPrincipal

logger = structlog.get_logger(__name__)

if TYPE_CHECKING:
    from fastapi import Request

    from palatium_ai.application.services.session_service import SessionService


def assert_session_access(
    *,
    request: Request,
    principal: AuthPrincipal,
    session: SessionRecord | None,
    allow_missing: bool = False,
    allow_claim: bool = False,
) -> SessionRecord | None:
    """Enforce that the principal owns the session (or is admin).

    Missing sessions are allowed when `allow_missing` is True (fresh thread before first turn).
    Unowned (`user_id is None`) sessions are admin-only — never claimable by strangers.
    """
    decision = evaluate_session_access(
        owner_user_id=session.user_id if session is not None else None,
        caller_user_id=principal.subject,
        is_admin=principal_is_admin(request, principal),
        allow_missing=allow_missing,
        session_exists=session is not None,
        allow_claim=allow_claim,
    )
    if decision.allowed:
        return session
    if decision.reason == "session_not_found":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    # F29: the status is the fact of the class, the body is a closed-vocabulary token.
    # The client decides to draw the «not your dialog» barrier by the token, never by the
    # bare 403: a reverse proxy/WAF answers 403 for its own reasons, and «the server closed
    # access to this dialog» would then be a false statement about the other party.
    logger.info("session.access_denied", reason=decision.reason)
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=SESSION_ACCESS_DENIED,
    )


async def load_session_for_principal(
    *,
    request: Request,
    principal: AuthPrincipal,
    session_service: SessionService,
    thread_id: str,
    allow_missing: bool = False,
    allow_claim: bool = False,
) -> SessionRecord | None:
    """Fetch session and apply ownership gate (read-safe by default)."""
    session = await session_service.get_session(thread_id=thread_id)
    return assert_session_access(
        request=request,
        principal=principal,
        session=session,
        allow_missing=allow_missing,
        allow_claim=allow_claim,
    )


async def ensure_session_for_principal(
    *,
    request: Request,
    principal: AuthPrincipal,
    session_service: SessionService,
    thread_id: str,
    last_operation: str,
) -> SessionRecord | None:
    """Owner-check a client-minted thread and materialise its session row.

    A thread id is minted by the client, so a first action can arrive before any
    chat turn: attachment upload, memory HITL card, and later ``GET /hitl/{card}``
    (``allow_missing=False``). ``allow_missing=True`` alone leaves no row, and the
    follow-up read then 404s *after* a successful mutation. One helper owns that
    contract so the ordering cannot drift per router (055).
    """
    # Ownership gate only: the row is not read for data, the call raises before the
    # mutation below. Binding it to a variable invited "return the checked row" — but a
    # fresh client-minted thread has no row yet, so the touched one is the answer (055).
    await load_session_for_principal(
        request=request,
        principal=principal,
        session_service=session_service,
        thread_id=thread_id,
        allow_missing=True,
    )
    return await session_service.touch_session(
        thread_id=thread_id,
        user_id=principal.subject,
        # Tenant rides along with the owner: a thread whose first action is an
        # attachment upload must still be scoped for the manager compliance export
        # (``session_tenant``), and ``org_id`` is a server-control key clients cannot
        # write through the session PATCH.
        context_patch={"last_operation": last_operation, "org_id": (principal.org_id or "").strip()},
        status="active",
    )


def assert_thread_tenant_access(
    *,
    request: Request,
    principal: AuthPrincipal,
    thread_context: dict[str, object],
    thread_owner_id: str | None,
) -> None:
    """Refuse a cross-tenant manager read (compliance export) with 403.

    Role alone is not scope: a manager of org-A must not list org-B's attachment
    metadata by guessing a thread id. The thread's tenant is the server-stamped
    ``context["org_id"]``; unknown tenant is denied unless the caller owns the thread.
    """
    decision = evaluate_org_access(
        thread_org_id=session_tenant(thread_context),
        thread_owner_id=thread_owner_id,
        caller_org_id=principal.org_id,
        caller_user_id=principal.subject,
        is_admin=principal_is_admin(request, principal),
    )
    if not decision.allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not allowed to export another tenant's thread",
        )
