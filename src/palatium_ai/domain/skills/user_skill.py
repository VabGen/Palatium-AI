# src/palatium_ai/domain/skills/user_skill.py

"""User-authored skills — persisted per user, merged into the catalog at read time.

The shipped catalog lives on disk (``skills/procedural``) and is the same for everyone.
A skill the user created from their own documents is the opposite: private to them, and
the API container is read-only, so its home is Postgres under FORCE RLS (stage 3b of the
Skills surface). This module is the pure half — the shape of a row, and how a row answers
the four reads the catalog port already defines. It performs no I/O, so the merge rules
(what a card says, which file a body comes from) are testable without a database.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from pydantic import BaseModel, Field

from palatium_ai.domain.skills.frontmatter import is_safe_skill_name, parse_skill_frontmatter
from palatium_ai.domain.skills.types import (
    SKILL_CATEGORIES,
    SkillCategory,
    SkillDetail,
    SkillFile,
    SkillFileContent,
    SkillReference,
    SkillSummary,
)

#: ``SKILL.md`` is instructions, not a document: 50k chars is the same ceiling the
#: reference reader applies, so a stored skill can never read back as "truncated".
MAX_USER_SKILL_MD_CHARS = 50_000
#: ``reference.md`` is quoted source material; it may be much longer than the card body.
MAX_USER_REFERENCE_MD_CHARS = 200_000
#: Files a user skill can contain. A user skill is the draft composer's output, not an
#: arbitrary directory, so the listing is closed instead of scanned.
SKILL_MD = "SKILL.md"
REFERENCE_MD = "reference.md"


class UserSkillRecord(BaseModel):
    """One stored user skill: the folder as two markdown files, plus its card fields.

    ``description``/``version``/``category`` are denormalized from the frontmatter so the
    catalog page can render a card without parsing every body. They are still validated
    against ``skill_md`` on write (see :func:`build_user_skill_record`), so the copy cannot
    drift from the file the agent reads.
    """

    model_config = {"frozen": True}

    user_id: str = Field(min_length=1, max_length=128)
    #: Provenance only (which workspace created it): reads scope by user, like opt-outs.
    org_id: str = Field(default="", max_length=128)
    name: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=500)
    version: str = Field(default="0.0.0", max_length=32)
    category: SkillCategory | None = None
    skill_md: str = Field(min_length=1, max_length=MAX_USER_SKILL_MD_CHARS)
    reference_md: str = Field(default="", max_length=MAX_USER_REFERENCE_MD_CHARS)
    created_at: datetime | None = None
    updated_at: datetime | None = None


class UserSkillStorePort(Protocol):
    """Read/write one user's authored skills.

    Every method takes an explicit ``user_id`` and binds it as the RLS scope; a store
    implementation must never answer without it.
    """

    async def list_skills(self, *, user_id: str) -> tuple[UserSkillRecord, ...]:
        """All skills this user authored, ordered by name."""
        ...

    async def get_skill(self, *, user_id: str, name: str) -> UserSkillRecord | None:
        """One skill by name, or ``None`` — never a foreign user's row."""
        ...

    async def upsert_skill(self, *, record: UserSkillRecord) -> UserSkillRecord:
        """Create or replace the row; returning the stored record keeps timestamps honest."""
        ...

    async def delete_skill(self, *, user_id: str, name: str) -> bool:
        """Delete one skill; ``False`` when there was nothing to delete."""
        ...


def build_user_skill_record(
    *,
    user_id: str,
    org_id: str | None,
    name: str,
    description: str,
    category: str,
    skill_md: str,
    reference_md: str,
) -> UserSkillRecord:
    """Validate a save request into a record; a malformed skill is rejected, not stored.

    The frontmatter is the single source of the card fields: the row's ``description`` /
    ``version`` are read from it, not taken from the request, so the catalog cannot show
    one description while the agent reads another. The requested ``name`` and
    ``description`` must match it — a silent rename would make ``skill_reference`` answer
    for a name the user never chose.
    """
    safe_name = name.strip()
    if not is_safe_skill_name(safe_name):
        msg = f"unsafe skill name: {name!r}"
        raise ValueError(msg)
    if category not in SKILL_CATEGORIES:
        msg = f"unknown category: {category!r}"
        raise ValueError(msg)
    body = (skill_md or "").replace("\r\n", "\n")
    if not body.strip():
        msg = "skill_md is empty"
        raise ValueError(msg)
    if len(body) > MAX_USER_SKILL_MD_CHARS:
        msg = f"skill_md exceeds {MAX_USER_SKILL_MD_CHARS} characters"
        raise ValueError(msg)
    reference = (reference_md or "").replace("\r\n", "\n")
    if len(reference) > MAX_USER_REFERENCE_MD_CHARS:
        msg = f"reference.md exceeds {MAX_USER_REFERENCE_MD_CHARS} characters"
        raise ValueError(msg)
    try:
        parsed = parse_skill_frontmatter(body)
    except ValueError as exc:
        msg = f"invalid SKILL.md frontmatter: {exc}"
        raise ValueError(msg) from exc
    if parsed.name != safe_name:
        msg = f"frontmatter.name '{parsed.name}' must equal skill name '{safe_name}'"
        raise ValueError(msg)
    if description.strip() and parsed.description.strip() != description.strip():
        msg = "frontmatter.description must equal the requested description"
        raise ValueError(msg)
    return UserSkillRecord(
        user_id=user_id.strip(),
        org_id=(org_id or "").strip(),
        name=safe_name,
        description=parsed.description.strip(),
        version=parsed.version,
        category=category,
        skill_md=body,
        reference_md=reference,
    )


def merge_skill_summaries(
    base: Sequence[SkillSummary],
    extra: Sequence[SkillSummary],
) -> tuple[SkillSummary, ...]:
    """Product rows plus the caller's own; a shipped name wins and order stays stable.

    Two readers need the exact same merge — the prompt catalog and ``skill_search`` —
    or a skill searchable would not be listed and vice versa. Extras are appended in
    name order so a repeated read on the same input produces the same string.
    """
    if not extra:
        return tuple(base)
    seen = {summary.name for summary in base}
    merged = list(base)
    for summary in sorted(extra, key=lambda item: item.name):
        if summary.name in seen:
            continue
        seen.add(summary.name)
        merged.append(summary)
    return tuple(merged)


def user_skill_summary(record: UserSkillRecord) -> SkillSummary:
    """Level-1 card, identical in shape to a filesystem skill's summary."""
    return SkillSummary(
        name=record.name,
        description=record.description,
        version=record.version,
        has_reference=bool(record.reference_md.strip()),
        shapes=(),
        category=record.category,
    )


def user_skill_detail(record: UserSkillRecord) -> SkillDetail:
    """Card + the folder as it is stored: ``SKILL.md`` first, ``reference.md`` second."""
    files = [SkillFile(path=SKILL_MD, size=len(record.skill_md.encode("utf-8")))]
    if record.reference_md.strip():
        files.append(SkillFile(path=REFERENCE_MD, size=len(record.reference_md.encode("utf-8"))))
    return SkillDetail(
        name=record.name,
        description=record.description,
        version=record.version,
        category=record.category,
        shapes=(),
        files=tuple(files),
    )


def user_skill_reference(record: UserSkillRecord, *, max_chars: int) -> SkillReference:
    """Level-3 body: ``reference.md`` when present, else the SKILL.md text without header.

    Same rule as the filesystem catalog: evidence lives in the reference, the card body is
    the fallback. Truncation is reported, never silent.
    """
    cap = max(500, int(max_chars))
    if record.reference_md.strip():
        content = record.reference_md
        path = REFERENCE_MD
        kind = "reference"
    else:
        raw = record.skill_md
        try:
            content = parse_skill_frontmatter(raw).body
        except ValueError:
            content = raw
        path = SKILL_MD
        kind = "skill_body"
    truncated = len(content) > cap
    return SkillReference(
        name=record.name,
        kind=kind,
        content=content[:cap] if truncated else content,
        truncated=truncated,
        path=path,
    )


def read_user_skill_file(record: UserSkillRecord, path: str, *, max_chars: int) -> SkillFileContent | None:
    """Read one *listed* file; anything else is ``None`` — the same guard as the disk tree."""
    normalized = path.strip().lstrip("/")
    if normalized == SKILL_MD:
        content = record.skill_md
    elif normalized == REFERENCE_MD and record.reference_md.strip():
        content = record.reference_md
    else:
        return None
    cap = max(500, int(max_chars))
    truncated = len(content) > cap
    return SkillFileContent(
        path=normalized,
        content=content[:cap] if truncated else content,
        truncated=truncated,
    )


__all__ = [
    "MAX_USER_REFERENCE_MD_CHARS",
    "MAX_USER_SKILL_MD_CHARS",
    "REFERENCE_MD",
    "SKILL_MD",
    "UserSkillRecord",
    "UserSkillStorePort",
    "build_user_skill_record",
    "merge_skill_summaries",
    "read_user_skill_file",
    "user_skill_detail",
    "user_skill_reference",
    "user_skill_summary",
]
