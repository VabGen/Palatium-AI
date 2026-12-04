# src/palatium_ai/application/services/sed_session.py

"""Request-scoped SED session signal for Continuity (bearer and/or org_id)."""

from __future__ import annotations

from palatium_ai.core.security.sed_bearer_context import current_sed_bearer
from palatium_ai.domain.policies.identity_org_session import IdentityOrgSessionPolicy


def resolve_has_sed_session(*, org_id: str | None = None) -> bool:
    """True when JWT tenant org or a live SED bearer is bound for this request."""
    if IdentityOrgSessionPolicy.session_org_id(org_id) is not None:
        return True
    return bool(current_sed_bearer())


__all__ = ["resolve_has_sed_session"]
