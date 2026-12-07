# src/palatium_ai/core/config/skills.py

"""Procedural skill catalog roots (Wave M6 / 065)."""

from __future__ import annotations

import os

from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import NoDecode

from .base import BaseConfig


class SkillsConfig(BaseConfig):
    """Filesystem roots for product procedural skills (not `.agent/` DX memory).

    ``FilesystemSkillCatalog`` indexes roots once per process — restart after
    editing ``SKILL.md`` / ``reference.md`` (no hot-reload).
    """

    # NoDecode: pydantic-settings JSON-decodes complex envs before validators;
    # SKILLS_ROOTS=skills/procedural (pathsep string) must not require JSON.
    roots: Annotated[tuple[str, ...], NoDecode] = Field(
        default=("skills/procedural",),
        validation_alias="SKILLS_ROOTS",
        description="OS pathsep-separated roots relative to process cwd / absolute.",
    )
    catalog_max_chars: int = Field(
        default=8_000,
        ge=200,
        le=20_000,
        validation_alias="SKILLS_CATALOG_MAX_CHARS",
    )
    #: Dark launch of the hybrid selector (lexical + description similarity + domain
    #: prior) in ``domain/skills/hybrid.py``. Off by default: the gain is measured on the
    #: frozen K0 split (small, and with no empty-expectation items), so it cannot yet price
    #: a false pick. Turn it on only after an out-of-domain set exists and the numbers hold.
    hybrid_ranker: bool = Field(
        default=False,
        validation_alias="SKILLS_HYBRID_RANKER",
        description="When true, in-turn hydration ranks with the hybrid selector.",
    )
    reference_max_chars: int = Field(
        default=12_000,
        ge=500,
        le=50_000,
        validation_alias="SKILLS_REFERENCE_MAX_CHARS",
    )
    #: CMD4 — self-authored skills via ``skill_manage`` (HITL + lint). Default off until soak.
    allow_self_authored: bool = Field(
        default=False,
        validation_alias="ALLOW_SELF_AUTHORED_SKILLS",
        description="When false, mcp:platform.skill_manage returns Feature disabled.",
    )
    #: Document → skill draft intake (Stage 3). Kimi accepts three files; the count is a
    #: product promise the UI renders, so it is configuration rather than a hidden literal.
    draft_max_files: int = Field(
        default=3,
        ge=1,
        le=10,
        validation_alias="SKILLS_DRAFT_MAX_FILES",
    )
    #: Per-file cap for drafting. Kept at the attachment intake (50 MiB) deliberately:
    #: two different "largest file we accept" numbers drift, and this path holds bytes in
    #: memory while a pure-Python parser walks them.
    draft_max_file_bytes: int = Field(
        default=50 * 1024 * 1024,
        ge=1024,
        le=512 * 1024 * 1024,
        validation_alias="SKILLS_DRAFT_MAX_FILE_BYTES",
    )
    #: Product lock path (relative to cwd or absolute); separate from DX skills-lock.json.
    product_lock_path: str = Field(
        default="skills/procedural/skills-lock.json",
        min_length=1,
        max_length=512,
        validation_alias="SKILLS_PRODUCT_LOCK_PATH",
    )

    @field_validator("roots", mode="before")
    @classmethod
    def _split_roots(cls, value: object) -> object:
        if isinstance(value, str):
            parts = [p.strip() for p in value.split(os.pathsep) if p.strip()]
            return tuple(parts) if parts else ("skills/procedural",)
        if isinstance(value, list):
            return tuple(str(p).strip() for p in value if str(p).strip())
        return value
