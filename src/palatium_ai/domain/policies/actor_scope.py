# src/palatium_ai/domain/policies/actor_scope.py

"""Trusted actor of the current MCP tool call (host-set, never model-set).

A platform tool runs in-process and is invoked by name plus JSON arguments, so the
arguments cannot carry who is asking: the pinned input schema forbids extra properties and
a model could forge them anyway. The host therefore publishes the authenticated actor into
a ``ContextVar`` right before ``tools/call``, and tool implementations that read tenant
data (``skill_reference`` over the caller's own skills) read it back here.

The scope is per task, not global: two concurrent turns of two users cannot see each
other's identity, and a tool that forgets to open a scope gets an empty actor instead of a
stale one (fail-closed, same spirit as the RLS predicate).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class ActorScope:
    """The authenticated caller of the tool call in flight."""

    user_id: str = ""
    org_id: str = ""

    @property
    def has_user(self) -> bool:
        return bool(self.user_id.strip())


_current: ContextVar[ActorScope | None] = ContextVar("palatium_actor_scope", default=None)
_EMPTY = ActorScope()


def current_actor() -> ActorScope:
    """The actor of the enclosing call, or an empty scope outside any call."""
    return _current.get() or _EMPTY


@contextmanager
def actor_scope(*, user_id: str, org_id: str = "") -> Iterator[ActorScope]:
    """Bind the trusted actor for the duration of one tool call.

    Nested scopes are allowed and restore the outer value on exit, so a caller that wraps
    a whole turn and a callee that wraps one call cannot leak into the next turn.
    """
    scope = ActorScope(user_id=(user_id or "").strip(), org_id=(org_id or "").strip())
    token = _current.set(scope)
    try:
        yield scope
    finally:
        _current.reset(token)


__all__ = ["ActorScope", "actor_scope", "current_actor"]
