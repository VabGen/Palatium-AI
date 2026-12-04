# src/palatium_ai/core/security/sed_bearer_context.py

"""Request-scoped Канцлер SED bearer (distinct from Palatium inbound JWT)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token

sed_bearer_var: ContextVar[str | None] = ContextVar("sed_user_bearer", default=None)


def set_sed_bearer(token: str | None) -> Token[str | None]:
    """Bind SED user bearer for the current request (empty → clear)."""
    cleaned = token.strip() if isinstance(token, str) else None
    return sed_bearer_var.set(cleaned or None)


def reset_sed_bearer(token: Token[str | None]) -> None:
    """Restore prior SED bearer binding."""
    sed_bearer_var.reset(token)


def current_sed_bearer() -> str | None:
    """Return the request-scoped SED bearer, if any."""
    return sed_bearer_var.get()


@contextmanager
def bind_sed_bearer(token: str | None) -> Iterator[None]:
    """Context manager for tests and non-middleware call sites."""
    handle = set_sed_bearer(token)
    try:
        yield
    finally:
        reset_sed_bearer(handle)
