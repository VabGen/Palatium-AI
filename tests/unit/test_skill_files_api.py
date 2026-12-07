# tests/unit/test_skill_files_api.py

"""Skill folder files: the detail tree may only list real text files and read them back."""

from __future__ import annotations

from pathlib import Path

import pytest

from palatium_ai.infrastructure.skills.filesystem_skill_catalog import FilesystemSkillCatalog


def _skill(tmp_path: Path, name: str = "folder-skill") -> Path:
    skill_dir = tmp_path / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\nversion: 1.0.0\ndescription: Lists its own files.\n---\n\n# Body\n",
        encoding="utf-8",
    )
    (skill_dir / "reference.md").write_text("# Reference\n\nDetail.\n", encoding="utf-8")
    modules = skill_dir / "modules"
    modules.mkdir()
    (modules / "phase-two.md").write_text("# Phase two\n", encoding="utf-8")
    return skill_dir


def _catalog(root: Path) -> FilesystemSkillCatalog:
    return FilesystemSkillCatalog((str(root),), base_dir=root)


def test_detail_lists_skill_md_first(tmp_path: Path) -> None:
    skill_dir = _skill(tmp_path)

    detail = _catalog(tmp_path).get_detail("folder-skill")

    assert detail is not None
    assert [file.path for file in detail.files] == [
        "SKILL.md",
        "reference.md",
        "modules/phase-two.md",
    ]
    assert detail.files[0].size == (skill_dir / "SKILL.md").stat().st_size


def test_detail_skips_hidden_and_temp_files(tmp_path: Path) -> None:
    skill_dir = _skill(tmp_path)
    (skill_dir / ".draft.md").write_text("secret\n", encoding="utf-8")
    (skill_dir / "notes.md.tmp").write_text("half written\n", encoding="utf-8")

    detail = _catalog(tmp_path).get_detail("folder-skill")

    assert detail is not None
    assert [file.path for file in detail.files] == [
        "SKILL.md",
        "reference.md",
        "modules/phase-two.md",
    ]


def test_detail_skips_files_above_reader_cap(tmp_path: Path) -> None:
    skill_dir = _skill(tmp_path)
    (skill_dir / "huge.md").write_text("x" * 300_000, encoding="utf-8")

    detail = _catalog(tmp_path).get_detail("folder-skill")

    assert detail is not None
    assert "huge.md" not in [file.path for file in detail.files]


def test_read_file_returns_listed_module(tmp_path: Path) -> None:
    _skill(tmp_path)

    body = _catalog(tmp_path).read_file("folder-skill", "modules/phase-two.md")

    assert body is not None
    assert body.path == "modules/phase-two.md"
    assert body.content == "# Phase two\n"


@pytest.mark.parametrize(
    "path",
    (
        "../folder-skill/SKILL.md",
        "modules/../../folder-skill/SKILL.md",
        "modules/missing.md",
        "",
        "SKILL.md ",
    ),
)
def test_read_file_refuses_paths_outside_the_listing(tmp_path: Path, path: str) -> None:
    _skill(tmp_path)

    assert _catalog(tmp_path).read_file("folder-skill", path) is None


def test_read_file_refuses_hidden_file_even_inside_folder(tmp_path: Path) -> None:
    skill_dir = _skill(tmp_path)
    (skill_dir / ".draft.md").write_text("secret\n", encoding="utf-8")

    assert _catalog(tmp_path).read_file("folder-skill", ".draft.md") is None


def test_detail_and_read_file_unknown_skill(tmp_path: Path) -> None:
    _skill(tmp_path)
    catalog = _catalog(tmp_path)

    assert catalog.get_detail("nope") is None
    assert catalog.read_file("nope", "SKILL.md") is None
