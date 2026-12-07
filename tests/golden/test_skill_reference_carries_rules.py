# tests/golden/test_skill_reference_carries_rules.py

"""Level-3 skill payload: the rules body comes first, the reference detail after it.

Defect class this pins (found 2026-12-05 while splitting three oversized Kimi packs):
``skill_reference`` served ``reference.md`` **instead of** ``SKILL.md`` whenever both
existed. Every skill that keeps its rules in the body and its examples in the reference
had those rules unreachable — the in-turn hydration keeps only the first few thousand
characters, and the body was not in the string at all. The reader could see worked
examples and be told "rules live in SKILL.md" with no path to them.

The fix is order, not size: body, blank line, reference. A skill without a reference is
still exactly its body, and the reader cap still reports ``truncated`` honestly. Changing
the order back (or dropping the body again) must edit this file in the same PR.

The split-pack cases build their fixture on disk (``tmp_path``), not from the shipped
catalog: the three curated packs that used to carry this contract were removed on
2026-12-07 for unconfirmed provenance, and a gate that dies with curated content is not a
gate. The fixture keeps the shape that exposed the defect — rules in the body, examples in
the reference, body small enough to fit the hydration window.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from palatium_ai.domain.skills.frontmatter import parse_skill_frontmatter
from palatium_ai.infrastructure.skills.filesystem_skill_catalog import FilesystemSkillCatalog

_ROOT = Path(__file__).resolve().parents[2] / "skills" / "procedural"
#: The reader cap of the in-turn hydration (``skill_hydrate._MAX_CHARS_PER_SKILL``).
_HYDRATION_CHARS = 4_000
#: The default reader cap (``FilesystemSkillCatalog(reference_max_chars=...)``).
_READER_CAP = 12_000

_RULES_BODY = "# Rules\n\n" + "\n".join(f"- rule {i}: call skill_reference before answering." for i in range(20))
_REFERENCE = "— reference\n\n" + "\n".join(f"example {i}: a worked case." for i in range(50))


@pytest.fixture(scope="module")
def catalog() -> FilesystemSkillCatalog:
    return FilesystemSkillCatalog(("skills/procedural",), base_dir=_ROOT.parents[1])


def _write_split_pack(root: Path, name: str, *, body: str, reference: str) -> None:
    """A skill whose rules are in the body and whose detail is in the reference."""
    skill_dir = root / name
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\nversion: 1.0.0\ndescription: Fixture skill for the level-3 order gate.\n---\n\n{body}\n",
        encoding="utf-8",
    )
    (skill_dir / "reference.md").write_text(reference, encoding="utf-8")


@pytest.fixture()
def split_catalog(tmp_path: Path) -> FilesystemSkillCatalog:
    _write_split_pack(tmp_path / "packs", "fixture-split", body=_RULES_BODY, reference=_REFERENCE)
    return FilesystemSkillCatalog(("packs",), base_dir=tmp_path)


def test_the_rules_body_comes_first_in_the_payload(catalog: FilesystemSkillCatalog) -> None:
    body = parse_skill_frontmatter((_ROOT / "answer-formatting" / "SKILL.md").read_text("utf-8")).body.strip()
    doc = catalog.get_reference("answer-formatting")
    assert doc is not None
    assert doc.kind == "reference"
    assert doc.content.startswith(body)
    # The reference is still there, after the rules, and marked as the source file.
    assert "— reference" in doc.content
    assert doc.path == "reference.md"


def test_the_hydrated_window_keeps_the_rule_not_just_the_examples(catalog: FilesystemSkillCatalog) -> None:
    doc = catalog.get_reference("answer-formatting")
    assert doc is not None
    window = doc.content[:_HYDRATION_CHARS]
    assert "## 2. Hard rules" in window
    assert "Answer first." in window


def test_a_split_skill_delivers_both_halves(split_catalog: FilesystemSkillCatalog) -> None:
    """Body first, then the reference, both inside the reader cap: the original defect class."""
    doc = split_catalog.get_reference("fixture-split")
    assert doc is not None
    assert doc.kind == "reference"
    assert doc.path == "reference.md"
    assert doc.truncated is False
    assert doc.content.startswith(_RULES_BODY)
    rules_at = doc.content.index(_RULES_BODY)
    reference_at = doc.content.index("— reference")
    assert rules_at == 0
    assert reference_at > rules_at, "the reference must come after the rules, never instead of them"


def test_the_hydration_window_holds_the_rules_of_a_split_pack(split_catalog: FilesystemSkillCatalog) -> None:
    doc = split_catalog.get_reference("fixture-split")
    assert doc is not None
    window = doc.content[:_HYDRATION_CHARS]
    # Every rule reaches the reader: a clipped tail of the rules would be the same defect
    # in a smaller font.
    assert window.startswith("# Rules")
    for index in range(20):
        assert f"- rule {index}:" in window


def test_a_split_pack_over_the_cap_reports_truncation_honestly(tmp_path: Path) -> None:
    """The cap trims the tail and says so; the rules still lead the payload."""
    oversized = "— reference\n\n" + "\n".join(f"example {i}: a worked case." for i in range(600))
    _write_split_pack(tmp_path / "packs", "fixture-overflow", body=_RULES_BODY, reference=oversized)
    catalog = FilesystemSkillCatalog(("packs",), base_dir=tmp_path)
    doc = catalog.get_reference("fixture-overflow")
    assert doc is not None
    assert doc.truncated is True
    assert len(doc.content) == _READER_CAP
    assert doc.content.startswith(_RULES_BODY), "the cap must cut the examples, not the rules"
