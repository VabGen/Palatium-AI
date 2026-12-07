# src/palatium_ai/domain/skills/port.py

"""Skill catalog port — filesystem-backed procedural skills (L5), not medium DB."""

from __future__ import annotations

from collections.abc import (
    Sequence,
    Set as AbstractSet,
)
from typing import Protocol

from palatium_ai.domain.skills.types import SkillDetail, SkillFileContent, SkillReference, SkillSummary


class SkillCatalogPort(Protocol):
    """List summaries for JIT context; load reference on demand via MCP tool."""

    def list_summaries(self) -> tuple[SkillSummary, ...]:
        """Return unique skill cards (name + description); no bodies."""
        ...

    def get_reference(self, name: str) -> SkillReference | None:
        """Load the ``SKILL.md`` body, then ``reference.md`` when present; None if unknown."""
        ...

    def get_detail(self, name: str) -> SkillDetail | None:
        """Card + file list for the detail view (no bodies); None if unknown."""
        ...

    def read_file(self, name: str, path: str) -> SkillFileContent | None:
        """Read one text file of a skill folder; None for unsafe or unreadable paths."""
        ...

    def format_catalog(
        self,
        *,
        max_chars: int,
        query: str = "",
        exclude: AbstractSet[str] = frozenset(),
        extra_summaries: Sequence[SkillSummary] = (),
        pinned: Sequence[str] = (),
    ) -> str:
        """Compact catalog string for ContextBuilder key ``skill_catalog``.

        ``query`` is the turn's ask. It never hides a skill: it decides which entries
        keep a full description when the budget is tight (progressive disclosure).

        ``exclude`` is the user's opt-out set: those skills must not appear at all, so
        routing cannot select a skill the user removed.

        ``extra_summaries`` are the caller's own skills (stage 3b: rows in Postgres, not
        files on disk). They enter the same string, so the selector can reach them; a
        name already shipped by the product catalog wins, so a user row can never shadow
        a shipped skill that ``skill_reference`` would resolve first anyway.

        ``pinned`` are the skills the user attached to this turn in the composer (stage
        4). They are listed first with a marker and keep a verbatim description, because
        an explicit choice outranks the relevance budget; ``exclude`` still wins over a
        pin, and the pin is reported as unresolved rather than resurrecting a removed
        skill.
        """
        ...


class WritableSkillCatalogPort(SkillCatalogPort, Protocol):
    """Optional write surface for HITL ``skill_manage`` (CMD4). Read-only catalogs omit this."""

    def upsert_skill(self, *, name: str, content: str) -> SkillSummary:
        """Atomically write ``SKILL.md`` under the product root; refresh index + lock."""
        ...

    def delete_skill(self, *, name: str) -> bool:
        """Remove a self-authored skill directory; True when something was deleted."""
        ...

    def invalidate_index(self) -> None:
        """Drop cached index so the next read rescans the filesystem."""
        ...
