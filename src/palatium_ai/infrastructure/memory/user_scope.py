# src/palatium_ai/infrastructure/memory/user_scope.py

"""Resolve the owning ``user_id`` of a ``memory.entries`` row (060, diag-doc-1).

The owner is a property of the **namespace**, and the namespace is what callers
already filter on (``namespace == ns``). A payload field used to override it
(``value["user_id"]``), which is not a trust boundary: a write into ``chat/thread/<id>``
or ``org/<org>`` could be stamped with any user id, so the row landed in another
tenant's owner bucket while remaining invisible to every reader of its own namespace.
That is how "the same digest under two different user ids" is possible at all — the
digest is a hash of the text, and the owner column was caller-controlled.

Resolution order is therefore namespace-first and payload-last, and the payload may
only fill in an owner the namespace does not name (a system/unscoped write). For
``user``/``org``/thread namespaces the namespace always wins, so a writer cannot put
a row into a bucket it does not own.
"""

from __future__ import annotations

from palatium_ai.domain.memory.namespaces import thread_owner_id


def resolve_user_id(
    namespace: tuple[str, ...],
    value: dict[str, object] | None = None,
) -> str:
    """Derive the row owner from the namespace; the payload is never authoritative."""
    if not namespace:
        return _payload_owner(value) or "system"
    kind = namespace[0]
    if kind == "user" and len(namespace) >= 2:
        owner = str(namespace[1]).strip()
        if owner:
            return owner
    if kind == "org" and len(namespace) >= 2:
        tenant = str(namespace[1]).strip()
        if tenant:
            return f"org:{tenant}"
    if kind == "chat" and len(namespace) >= 3 and namespace[1] == "thread":
        # A thread's rows belong to the thread, not to whoever wrote the payload: reads
        # resolve the same value without any payload, so an override here would make the
        # row unreadable from the very namespace it lives in.
        thread = str(namespace[2]).strip()
        if thread:
            return thread_owner_id(thread)
    return _payload_owner(value) or "system"


def _payload_owner(value: dict[str, object] | None) -> str | None:
    """Owner named by the payload — only trusted when the namespace names none."""
    if value is None:
        return None
    raw = value.get("user_id")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None
