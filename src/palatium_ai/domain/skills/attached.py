# src/palatium_ai/domain/skills/attached.py

"""Composer skill attachment (stage 4): the user pins skills to ONE turn.

A pin is not an installation. The skill keeps living in the catalog (product folder or the
user's own row), and the opt-out set still wins: a skill the user removed from their page
is not routable by attaching it either — the page would otherwise offer a route the agent
refuses. The pin only says *this* ask is the one that skill was written for, so it is
resolved before the relevance scorer instead of after it.

The vocabulary is closed and small on purpose. A pin rides in the turn request, so it is
untrusted input: names must be legal skill ids (no path separators, no traversal) and the
list is capped, because every pin costs a reference body in the prompt.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated

from pydantic import StringConstraints

from palatium_ai.domain.skills.frontmatter import is_safe_skill_name

#: A legal skill id at the transport boundary: the same alphabet the frontmatter accepts,
#: so a name that passes here is a name ``skill_reference`` can resolve.
SkillName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$"),
]

#: Pins per turn. Two bodies at 4k chars each already spend a third of a small catalog
#: budget, and a turn that needs three separate procedures is not a targeted ask.
MAX_ATTACHED_SKILLS = 3


def parse_attached_skill_names(raw: Sequence[str] | None) -> tuple[str, ...]:
    """Normalize composer pins: legal ids only, duplicates folded, order kept, capped.

    ``ValueError`` is the contract for a client that sent something else — a traversal
    attempt or a fourth pin is a bug in the caller, not a turn to guess around.
    """
    if not raw:
        return ()
    names: list[str] = []
    seen: set[str] = set()
    for item in raw:
        name = str(item).strip()
        if not name:
            continue
        if not is_safe_skill_name(name):
            msg = f"unsafe skill name: {item!r}"
            raise ValueError(msg)
        if name in seen:
            continue
        seen.add(name)
        names.append(name)
    if len(names) > MAX_ATTACHED_SKILLS:
        msg = f"at most {MAX_ATTACHED_SKILLS} attached skills per turn, got {len(names)}"
        raise ValueError(msg)
    return tuple(names)


__all__ = ["MAX_ATTACHED_SKILLS", "SkillName", "parse_attached_skill_names"]
