# src/palatium_ai/domain/skills/frontmatter.py

"""Parse SKILL.md YAML frontmatter (name + description + version + shapes)."""

from __future__ import annotations

import re

from typing import NamedTuple, cast

import yaml

from palatium_ai.domain.skills.types import SKILL_CATEGORIES, SkillCategory
from palatium_ai.domain.types.axes import ResponseShape

_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.DOTALL)
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
#: Closed vocabulary of answer shapes a skill may declare (axes, not wording — 055).
_KNOWN_SHAPES: frozenset[str] = frozenset({"auto", "comparison_table", "document_analysis", "inventory", "plan", "prose"})


class ParsedSkillFrontmatter(NamedTuple):
    """Validated SKILL.md header plus markdown body (frontmatter stripped)."""

    name: str
    description: str
    version: str
    body: str
    #: Answer shapes this skill applies to. Empty = no axis claim (selection falls back
    #: to description overlap). Declared by the skill, never guessed by the pipeline.
    shapes: tuple[ResponseShape, ...] = ()
    #: Declared area (``category`` or ``metadata.category``); ``None`` = no claim.
    category: SkillCategory | None = None


def parse_skill_frontmatter(raw: str) -> ParsedSkillFrontmatter:
    """Return parsed skill doc; raises ValueError on invalid skill docs."""
    text = raw.replace("\r\n", "\n")
    match = _FRONTMATTER.match(text)
    if match is None:
        msg = "SKILL.md must start with YAML frontmatter (--- ... ---)"
        raise ValueError(msg)
    meta_raw, body = match.group(1), match.group(2)
    try:
        meta = yaml.safe_load(meta_raw) or {}
    except yaml.YAMLError as exc:
        msg = f"invalid SKILL.md frontmatter: {exc}"
        raise ValueError(msg) from exc
    if not isinstance(meta, dict):
        msg = "SKILL.md frontmatter must be a mapping"
        raise ValueError(msg)
    name = str(meta.get("name", "")).strip()
    description = str(meta.get("description", "")).strip()
    version = str(meta.get("version", "")).strip()
    if not _NAME_RE.match(name):
        msg = "SKILL.md frontmatter.name must match [a-z0-9][a-z0-9_-]{0,63}"
        raise ValueError(msg)
    if not description:
        msg = "SKILL.md frontmatter.description is required"
        raise ValueError(msg)
    if not _VERSION_RE.match(version):
        msg = "SKILL.md frontmatter.version must be semver MAJOR.MINOR.PATCH"
        raise ValueError(msg)
    shapes = _parse_shapes(meta.get("shapes"))
    return ParsedSkillFrontmatter(
        name=name,
        description=description[:500],
        version=version,
        body=body.strip(),
        shapes=shapes,
        category=_parse_category(meta),
    )


def _parse_shapes(raw: object) -> tuple[ResponseShape, ...]:
    """``shapes: [document_analysis]`` (or a comma string) → closed-vocabulary tuple.

    An unknown shape is a fail-closed error, not a silent no-match: a typo that quietly
    disables the skill's only axis is unreachable-by-accident, which is the bug class
    this field exists to fix.
    """
    if raw is None:
        return ()
    items: list[str] = []
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",")]
    elif isinstance(raw, list | tuple):
        items = [str(part).strip() for part in raw]
    else:
        msg = "SKILL.md frontmatter.shapes must be a list or a comma-separated string"
        raise ValueError(msg)
    out: list[ResponseShape] = []
    for item in items:
        if not item:
            continue
        if item not in _KNOWN_SHAPES:
            msg = f"SKILL.md frontmatter.shapes: unknown shape {item!r}"
            raise ValueError(msg)
        shape = cast("ResponseShape", item)
        if shape not in out:
            out.append(shape)
    return tuple(out)


def _parse_category(meta: dict[str, object]) -> SkillCategory | None:
    """``category: analysis`` (or ``metadata.category``) → closed-vocabulary value.

    Agent Skills allows arbitrary ``metadata``, so the area travels with the skill instead
    of an out-of-band table in the UI. An unknown value is a fail-closed error for the same
    reason as ``shapes``: a typo would silently drop the skill into "no area" and no test
    would notice.
    """
    raw: object = meta.get("category")
    if raw is None:
        nested = meta.get("metadata")
        if isinstance(nested, dict):
            raw = cast("dict[str, object]", nested).get("category")
    if raw is None:
        return None
    value = str(raw).strip().lower()
    if not value:
        return None
    if value not in SKILL_CATEGORIES:
        msg = f"SKILL.md frontmatter.category: unknown category {value!r}"
        raise ValueError(msg)
    return value


def is_safe_skill_name(name: str) -> bool:
    """True when ``name`` is a legal skill id (no path separators)."""
    return bool(_NAME_RE.match(name.strip()))
