"""Ownership policy for conversation threads.

Presentation GET helpers and IntentService mutate-path share the same core rule:
a bound owner cannot be replaced except by admin.

Existing unowned sessions (`user_id is None`) are admin-only. Allowing a stranger
to claim them would transfer residual MCP / dialog payloads (IDOR). Fresh threads
use `allow_missing=True` and bind owner on first touch.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from palatium_ai.domain.sessions.errors import SessionOwnershipError

AccessVerdict = Literal["allow", "deny", "claim"]


@dataclass(frozen=True, slots=True)
class SessionAccessDecision:
    """Outcome of evaluate_session_access."""

    verdict: AccessVerdict
    reason: str

    @property
    def allowed(self) -> bool:
        """True when the caller may read or continue the thread."""
        return self.verdict in {"allow", "claim"}


def evaluate_session_access(
    *,
    owner_user_id: str | None,
    caller_user_id: str | None,
    is_admin: bool = False,
    allow_missing: bool = False,
    session_exists: bool = True,
    allow_claim: bool = False,
) -> SessionAccessDecision:
    """Decide whether caller may use this thread (not a phrase/UX special case).

    `allow_claim` is retained for call-site compatibility but never grants access to
    an existing unowned session — residual data stays admin-only.
    """
    _ = allow_claim
    if not session_exists:
        if allow_missing:
            return SessionAccessDecision("allow", "missing_thread_may_be_created")
        return SessionAccessDecision("deny", "session_not_found")
    if is_admin:
        return SessionAccessDecision("allow", "admin")
    if owner_user_id is None:
        return SessionAccessDecision("deny", "unowned_not_readable")
    if caller_user_id is None or owner_user_id != caller_user_id:
        return SessionAccessDecision("deny", "owner_mismatch")
    return SessionAccessDecision("allow", "owner")


@dataclass(frozen=True, slots=True)
class OrgAccessDecision:
    """Outcome of ``evaluate_org_access`` (manager cross-tenant read gate)."""

    allowed: bool
    reason: str


def evaluate_org_access(
    *,
    thread_org_id: str | None,
    thread_owner_id: str | None,
    caller_org_id: str | None,
    caller_user_id: str | None,
    is_admin: bool = False,
) -> OrgAccessDecision:
    """Decide whether a manager may read a thread that belongs to another owner.

    Tenant is a property of the **thread**, stamped by the server from the caller's
    JWT (``sessions.context["org_id"]``, a server-control key); a client cannot write
    it through the session PATCH. The rule is fail-closed in both directions: an
    unknown thread tenant and an unknown caller tenant are both denials, because
    neither can prove the read is in scope. Two exceptions are positive proofs, not
    wildcards: an admin (documented break-glass role) and the thread's own owner
    (``user_id`` equality, which the ownership gate already enforces elsewhere).
    """
    if is_admin:
        return OrgAccessDecision(True, "admin")
    owner = (thread_owner_id or "").strip()
    caller = (caller_user_id or "").strip()
    if owner and caller and owner == caller:
        return OrgAccessDecision(True, "own_thread")
    thread_org = (thread_org_id or "").strip()
    caller_org = (caller_org_id or "").strip()
    if not thread_org:
        return OrgAccessDecision(False, "thread_tenant_unknown")
    if not caller_org:
        return OrgAccessDecision(False, "caller_tenant_missing")
    if thread_org != caller_org:
        return OrgAccessDecision(False, "org_mismatch")
    return OrgAccessDecision(True, "same_org")


def next_session_owner(*, existing_owner: str | None, incoming_user_id: str | None) -> str | None:
    """Return the owner to persist. Never overwrite a different bound owner."""
    if existing_owner is not None and incoming_user_id is not None and existing_owner != incoming_user_id:
        raise SessionOwnershipError(
            "Not allowed to bind this session to a different user",
        )
    if existing_owner is None:
        return incoming_user_id
    return existing_owner
