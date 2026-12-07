# tests/unit/test_user_skills_domain.py

"""User-authored skill rows: validation, the four catalogue reads, and the merge rule."""

from __future__ import annotations

import pytest

from palatium_ai.domain.skills.types import SkillSummary
from palatium_ai.domain.skills.user_skill import (
    MAX_USER_REFERENCE_MD_CHARS,
    MAX_USER_SKILL_MD_CHARS,
    build_user_skill_record,
    merge_skill_summaries,
    read_user_skill_file,
    user_skill_detail,
    user_skill_reference,
    user_skill_summary,
)

_SKILL_MD = """---
name: quarterly-report
description: Reproduce the investor report style
version: 0.1.0
category: documents
---
# Quarterly report

Read `reference.md` before writing.
"""


def _record(**overrides: object):
    payload = {
        "user_id": "user-1",
        "org_id": "org-1",
        "name": "quarterly-report",
        "description": "Reproduce the investor report style",
        "category": "documents",
        "skill_md": _SKILL_MD,
        "reference_md": "## source\nRevenue grew 12% YoY.\n",
    }
    payload.update(overrides)
    return build_user_skill_record(**payload)  # type: ignore[arg-type]


def test_the_card_comes_from_the_frontmatter_not_the_request() -> None:
    """A row cannot claim one description while the body the agent reads says another."""
    record = _record()
    summary = user_skill_summary(record)
    assert summary.name == "quarterly-report"
    assert summary.description == "Reproduce the investor report style"
    assert summary.version == "0.1.0"
    assert summary.category == "documents"
    assert summary.has_reference is True


def test_a_name_that_disagrees_with_the_frontmatter_is_rejected() -> None:
    with pytest.raises(ValueError, match="must equal skill name"):
        _record(name="other-name")


def test_a_description_that_disagrees_with_the_frontmatter_is_rejected() -> None:
    with pytest.raises(ValueError, match="description must equal"):
        _record(description="A completely different promise")


@pytest.mark.parametrize(
    "field, value, message",
    (
        ("name", "../etc/passwd", r"unsafe skill name"),
        ("category", "astrology", r"unknown category"),
        ("skill_md", "no frontmatter here", r"invalid SKILL\.md frontmatter"),
        ("skill_md", "---\nname: x\n---\n", r"invalid SKILL\.md frontmatter"),
    ),
)
def test_malformed_skills_never_become_rows(field: str, value: str, message: str) -> None:
    kwargs = {field: value}
    with pytest.raises(ValueError, match=message):
        _record(**kwargs)


def test_oversized_files_are_rejected_before_the_database() -> None:
    with pytest.raises(ValueError, match="skill_md exceeds"):
        _record(skill_md=_SKILL_MD + "x" * MAX_USER_SKILL_MD_CHARS)
    with pytest.raises(ValueError, match=r"reference\.md exceeds"):
        _record(reference_md="x" * (MAX_USER_REFERENCE_MD_CHARS + 1))


def test_the_detail_lists_only_the_files_that_exist() -> None:
    with_reference = user_skill_detail(_record())
    assert [file.path for file in with_reference.files] == ["SKILL.md", "reference.md"]

    body_only = user_skill_detail(_record(reference_md=""))
    assert [file.path for file in body_only.files] == ["SKILL.md"]


def test_the_reference_prefers_the_quoted_document_and_truncates_honestly() -> None:
    long_reference = "## source\n" + ("analyst note. " * 100)
    reference = user_skill_reference(_record(reference_md=long_reference), max_chars=500)
    assert reference.kind == "reference"
    assert reference.path == "reference.md"
    assert reference.truncated is True
    assert reference.content.startswith("## source")
    assert len(reference.content) == 500

    body_only = user_skill_reference(_record(reference_md=""), max_chars=5_000)
    assert body_only.kind == "skill_body"
    assert body_only.path == "SKILL.md"
    # Frontmatter is stripped for the agent: it must not read YAML as instructions.
    assert body_only.content.startswith("# Quarterly report")


def test_reading_a_file_is_membership_gated() -> None:
    record = _record()
    assert read_user_skill_file(record, "SKILL.md", max_chars=5_000) is not None
    assert read_user_skill_file(record, "reference.md", max_chars=5_000) is not None
    assert read_user_skill_file(record, "../secrets.md", max_chars=5_000) is None
    assert read_user_skill_file(record, "modules/hidden.md", max_chars=5_000) is None
    assert read_user_skill_file(_record(reference_md=""), "reference.md", max_chars=5_000) is None


def test_merge_keeps_one_card_per_name_and_prefers_the_shipped_skill() -> None:
    shipped = (
        SkillSummary(name="alpha", description="shipped alpha", version="1.0.0"),
        SkillSummary(name="beta", description="shipped beta", version="1.0.0"),
    )
    own = (
        SkillSummary(name="zeta", description="mine", version="0.1.0"),
        SkillSummary(name="alpha", description="mine too", version="9.9.9"),
    )
    merged = merge_skill_summaries(shipped, own)
    assert [summary.name for summary in merged] == ["alpha", "beta", "zeta"]
    assert merged[0].description == "shipped alpha"
