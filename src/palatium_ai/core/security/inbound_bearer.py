# src/palatium_ai/core/security/inbound_bearer.py

"""Per-request inbound access token (never log; never put in tool args).

Host verifies the widget/API ``Authorization`` bearer, then may forward the same
raw token to EDMS MCP as ``X-EDMS-User-Bearer`` (SED on-behalf-of). Kept out of
structlog context on purpose (020).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token

inbound_bearer_var: ContextVar[str | None] = ContextVar("inbound_bearer", default=None)


def set_inbound_bearer(token: str | None) -> Token[str | None]:
    """Bind raw bearer for the current request (empty → clear)."""
    cleaned = token.strip() if isinstance(token, str) else None
    return inbound_bearer_var.set(cleaned or None)


def reset_inbound_bearer(token: Token[str | None]) -> None:
    """Restore prior inbound bearer binding."""
    inbound_bearer_var.reset(token)


def current_inbound_bearer() -> str | None:
    """Return the request-scoped inbound bearer, if any."""
    return inbound_bearer_var.get()


@contextmanager
def bind_inbound_bearer(token: str | None) -> Iterator[None]:
    """Context manager for tests and non-middleware call sites."""
    handle = set_inbound_bearer(token)
    try:
        yield
    finally:
        reset_inbound_bearer(handle)
