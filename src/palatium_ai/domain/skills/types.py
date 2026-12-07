# src/palatium_ai/domain/skills/types.py

"""Procedural skill contracts — progressive disclosure (065 / Wave M6)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from palatium_ai.domain.types.axes import ResponseShape

#: Closed vocabulary of skill areas. It lives here, once, because two owners read it:
#: the frontmatter parser validates a declaration against it, and the UI groups cards by
#: it. A second copy in the browser would drift the moment a category is renamed.
SkillCategory = Literal["documents", "analysis", "planning", "engineering", "marketing", "localization"]

SKILL_CATEGORIES: tuple[SkillCategory, ...] = (
    "documents",
    "analysis",
    "planning",
    "engineering",
    "marketing",
    "localization",
)


class SkillSummary(BaseModel):
    """Level-1 card: always eligible for JIT context (name + description only)."""

    model_config = {"frozen": True}

    name: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=500)
    version: str = Field(default="0.0.0", max_length=32)
    has_reference: bool = False
    #: Answer shapes this skill declares (frontmatter ``shapes``). Empty = no axis claim;
    #: selection then falls back to description overlap. Axes are a closed vocabulary, so
    #: routing by shape is not a phrase list (055).
    shapes: tuple[ResponseShape, ...] = ()
    #: Area declared by the skill (frontmatter ``category`` / ``metadata.category``).
    #: ``None`` means the skill claims no area — the UI must not invent one for it.
    category: SkillCategory | None = None


class SkillReference(BaseModel):
    """Level-3 payload returned by ``skill_reference``: SKILL body, then reference.md."""

    model_config = {"frozen": True}

    name: str = Field(min_length=1, max_length=64)
    kind: str = Field(default="reference", max_length=32)
    content: str = Field(min_length=0, max_length=50_000)
    truncated: bool = False
    #: File this body came from, relative to the skill folder — the UI marks it in the tree.
    path: str = Field(default="SKILL.md", max_length=200)


class SkillFile(BaseModel):
    """One file of a skill folder — ``SKILL.md``, ``reference.md``, ``modules/*.md``.

    A skill is a directory, not a single document (open Agent Skills format), so the
    detail view must know what else ships with the body it is showing.
    """

    model_config = {"frozen": True}

    #: POSIX path relative to the skill folder; never absolute, never contains ``..``.
    path: str = Field(min_length=1, max_length=200)
    size: int = Field(default=0, ge=0)


class SkillDetail(BaseModel):
    """A skill card plus its file list (level 3 in the UI, still no bodies)."""

    model_config = {"frozen": True}

    name: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=500)
    version: str = Field(default="0.0.0", max_length=32)
    category: SkillCategory | None = None
    shapes: tuple[ResponseShape, ...] = ()
    files: tuple[SkillFile, ...] = ()


class SkillFileContent(BaseModel):
    """One file body from a skill folder; only text files are readable."""

    model_config = {"frozen": True}

    path: str = Field(min_length=1, max_length=200)
    content: str = Field(default="", max_length=50_000)
    truncated: bool = False
