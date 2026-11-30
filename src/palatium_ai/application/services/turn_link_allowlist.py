# src/palatium_ai/application/services/turn_link_allowlist.py

"""Per-turn ContextVar holding the URL allowlist of the answer (V2/D1).

The set is computed **once**, at turn entry, from inputs the turn itself owns: the
user's words, attachment fence bodies and the previous assistant answer. Every
preview funnel (``emit_answer_deltas``, the streaming emitter, ``emit_document_block``)
and the document boundary read it from here instead of threading a parameter through
a dozen call sites.

Binding before the graph is invoked is load-bearing: ``asyncio.create_task`` copies
the context at creation time, so a preview task spawned by a node sees the turn's set,
while a task created before binding would see the fail-closed empty set. Unbound (a
unit test, a background job) means *nothing is allowed* — the policy never guesses an
allowlist from the text it is about to sanitize.

The same binding carries the turn's **prose mode** (``FORMATTER_LINK_PROSE_MODE``):
``observe`` leaves unproven prose addresses in place and only reports them, so the
false-positive rate is measured before prose enforcement is switched on. Both values
are bound together because a mode that disagreed between the preview and the document
would repaint the answer on ``result`` (040). An unbound mode is ``enforce``: absence
of a turn is a bug, not a permission to relax the guard.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token

from palatium_ai.domain.policies.link_safety import LinkAllowlist, ProseMode

_EMPTY: LinkAllowlist = LinkAllowlist()
_current: ContextVar[LinkAllowlist | None] = ContextVar("turn_link_allowlist", default=None)
_mode: ContextVar[ProseMode | None] = ContextVar("turn_link_prose_mode", default=None)


def get_turn_link_allowlist() -> LinkAllowlist:
    """Allowlist of the active turn; empty (fail-closed) when no turn is bound."""
    return _current.get() or _EMPTY


def get_turn_link_prose_mode() -> ProseMode:
    """Prose mode of the active turn; ``enforce`` (fail-closed) when none is bound."""
    return _mode.get() or "enforce"


@contextmanager
def turn_link_allowlist(
    allowlist: LinkAllowlist,
    *,
    prose_mode: ProseMode = "enforce",
) -> Iterator[LinkAllowlist]:
    """Bind the allowlist (and prose mode) for one turn, before any of its tasks exist."""
    token: Token[LinkAllowlist | None] = _current.set(allowlist)
    mode_token: Token[ProseMode | None] = _mode.set(prose_mode)
    try:
        yield allowlist
    finally:
        _mode.reset(mode_token)
        _current.reset(token)


__all__ = ["get_turn_link_allowlist", "get_turn_link_prose_mode", "turn_link_allowlist"]
