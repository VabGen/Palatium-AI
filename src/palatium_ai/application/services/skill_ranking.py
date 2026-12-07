"""Bind the in-turn skill selector for a process (dark launch of the hybrid ranker).

Why a process binding and not a constructor argument. The selector is read inside
``hydrate_skill_references``, which receives only the rendered catalog text: threading a
boolean through two agents and the graph state would put a deployment decision into the
per-turn contract.

Why not only a ContextVar. ``ContextVar.set`` inside a startup handler mutates that task's
context copy, and the copy dies with the handler — a request task created later would read
the default again. So the deployment value lives in one module-global set at wiring, and the
ContextVar is the *scoped override* used by tests and by any caller that must pin a ranker
for one block. Reading is always explicit (``current_skill_ranker``), never a silent import.

The default is the shipping lexical scorer. A flag that defaults to the experimental path
is not a flag, it is a rollout.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

#: Shipping scorer: stemmed token overlap + declared answer shape (``domain/skills/select``).
LEXICAL_RANKER = "lexical"
#: Experimental: lexical + description similarity + domain prior (``domain/skills/hybrid``).
HYBRID_RANKER = "hybrid"

_RANKERS = frozenset({LEXICAL_RANKER, HYBRID_RANKER})

#: Deployment value, set once at wiring from ``SKILLS_HYBRID_RANKER``.
_default: str = LEXICAL_RANKER
#: Scoped override: ``None`` means "use the deployment value".
_override: ContextVar[str | None] = ContextVar("skill_ranker_override", default=None)


def _checked(name: str) -> str:
    if name not in _RANKERS:
        msg = f"unknown skill ranker {name!r}; known: {', '.join(sorted(_RANKERS))}"
        raise ValueError(msg)
    return name


def ranker_name(hybrid: bool) -> str:
    """Map the boolean env flag onto the closed ranker vocabulary."""
    return HYBRID_RANKER if hybrid else LEXICAL_RANKER


def configure_skill_ranker(name: str) -> None:
    """Set the process-wide selector (wiring calls this once; tests may reset it)."""
    global _default
    _default = _checked(name)


def current_skill_ranker() -> str:
    """Scoped override if one is bound, else the deployment value."""
    return _override.get() or _default


@contextmanager
def skill_ranker(name: str) -> Iterator[str]:
    """Bind ``name`` for the block; an unknown name is a programming error, not a fallback."""
    token = _override.set(_checked(name))
    try:
        yield name
    finally:
        _override.reset(token)


__all__ = [
    "HYBRID_RANKER",
    "LEXICAL_RANKER",
    "configure_skill_ranker",
    "current_skill_ranker",
    "ranker_name",
    "skill_ranker",
]
