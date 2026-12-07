# tests/unit/test_skill_category.py

"""Skill area metadata: declared in the skill, validated once in the domain parser."""

from __future__ import annotations

from pathlib import Path

import pytest

from palatium_ai.domain.skills.frontmatter import parse_skill_frontmatter
from palatium_ai.infrastructure.skills.filesystem_skill_catalog import FilesystemSkillCatalog


def _write_skill(root: Path, name: str, *, header_extra: str) -> None:
    skill_dir = root / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\nversion: 1.0.0\ndescription: Use when checking areas.\n{header_extra}---\n\n# Body\n",
        encoding="utf-8",
    )


def test_top_level_category_is_parsed() -> None:
    parsed = parse_skill_frontmatter("---\nname: demo\nversion: 1.0.0\ndescription: Demo.\ncategory: analysis\n---\n\nBody\n")
    assert parsed.category == "analysis"


def test_metadata_category_is_parsed() -> None:
    parsed = parse_skill_frontmatter(
        "---\nname: demo\nversion: 1.0.0\ndescription: Demo.\nmetadata:\n  category: documents\n---\n\nBody\n"
    )
    assert parsed.category == "documents"


def test_no_category_is_not_guessed() -> None:
    parsed = parse_skill_frontmatter("---\nname: demo\nversion: 1.0.0\ndescription: Demo.\n---\n\nBody\n")
    assert parsed.category is None


def test_unknown_category_fails_closed() -> None:
    with pytest.raises(ValueError, match="unknown category"):
        parse_skill_frontmatter("---\nname: demo\nversion: 1.0.0\ndescription: Demo.\ncategory: finance\n---\n\nBody\n")


def test_catalog_carries_declared_category(tmp_path: Path) -> None:
    _write_skill(tmp_path, "with-area", header_extra="category: engineering\n")
    _write_skill(tmp_path, "without-area", header_extra="")
    catalog = FilesystemSkillCatalog((str(tmp_path),), base_dir=tmp_path)

    by_name = {summary.name: summary for summary in catalog.list_summaries()}

    assert by_name["with-area"].category == "engineering"
    assert by_name["without-area"].category is None
