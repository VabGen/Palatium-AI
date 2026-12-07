# src/palatium_ai/domain/skills/workspace.py

"""Per-user skill workspace state: which shipped skills the user removed.

The product catalog (``skills/procedural``) is the workspace *pool*. A user starts with
every shipped skill enabled; removing one is an explicit, durable exception stored by
``SkillWorkspacePort``. The agent prompt and the catalog page both read the same
exception set, so a card on screen and a skill in the prompt cannot disagree.
"""

from __future__ import annotations

from typing import Protocol


class SkillWorkspacePort(Protocol):
    """Read and write one user's skill opt-outs."""

    async def disabled_names(self, *, user_id: str, org_id: str | None = None) -> frozenset[str]:
        """Names the user removed; empty set means "everything shipped is enabled"."""
        ...

    async def set_disabled(
        self,
        *,
        user_id: str,
        org_id: str | None = None,
        name: str,
        disabled: bool,
    ) -> None:
        """Idempotently remove (``True``) or restore (``False``) one skill."""
        ...


__all__ = ["SkillWorkspacePort"]
