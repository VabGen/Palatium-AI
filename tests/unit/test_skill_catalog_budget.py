# tests/unit/test_skill_catalog_budget.py

"""Product procedural catalog must stay reachable: no silent truncation.

The level-1 catalog is a hard budget (``SKILLS_CATALOG_MAX_CHARS``) and the selector only
sees what it contains. A tail cut off by the budget is invisible for the rest of the
process — indexed, listed in ``list_summaries``, never selected — so the budget is met by
clipping descriptions, and an absurd catalog states the overflow explicitly instead of
hiding it. Both are gates, not warnings.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from palatium_ai.core.config.skills import SkillsConfig
from palatium_ai.domain.skills.frontmatter import parse_skill_frontmatter
from palatium_ai.domain.skills.lint import lint_skill_markdown
from palatium_ai.domain.skills.select import (
    catalog_overflow_count,
    parse_skill_catalog_entries,
    select_skills_by_overlap,
)
from palatium_ai.infrastructure.skills.filesystem_skill_catalog import FilesystemSkillCatalog

_PRODUCT_ROOT = Path(__file__).resolve().parents[2] / "skills" / "procedural"
#: A budget the product catalog fits in without clipping. Grew with the catalog (16 → 81
#: skills after the Kimi import, ~20 800 chars full); it exists so these tests exercise the
#: *whole* index, not `SKILLS_CATALOG_MAX_CHARS`, which is deliberately smaller.
_FULL_CATALOG = 25_000


def _write_skill(root: Path, name: str, *, description: str) -> None:
    skill_dir = root / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    # YAML: quote the description — an unquoted ``Триггеры: …`` is a mapping, not a string.
    quoted = '"' + description.replace('"', "'") + '"'
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\nversion: 1.0.0\ndescription: {quoted}\n---\n\n# {name}\n",
        encoding="utf-8",
    )


#: One realistic ask per craft skill: the selector is the only door to the body.
_SCENARIOS: tuple[tuple[str, str], ...] = (
    ("document-drafting", "Составь возражение на заявление об увеличении исковых требований"),
    ("answer-formatting", "Сделай ответ красивее и структурированнее"),
    ("report-writing", "Нужна аналитическая записка для директора с выводами"),
    ("business-correspondence", "Напиши письмо клиенту в ответ на претензию"),
    ("meeting-minutes", "Сделай протокол совещания с решениями и поручениями"),
    ("plan-and-okr", "Составь план этапов проекта и OKR на квартал"),
    ("research-brief", "Собери обзор рынка и конкурентов с источниками"),
    ("data-analysis", "Объясни динамику метрик и падение конверсии"),
    ("presentation-outline", "Спланируй слайды для питча инвесторам"),
    ("product-spec", "Напиши техническое задание и критерии приёмки"),
    ("marketing-copy", "Напиши текст на лендинг и рекламное объявление"),
    ("academic-writing", "Отредактируй научную статью и аннотацию"),
    ("code-explanation", "Объясни, почему падает функция по стектрейсу"),
    ("translation-and-locale", "Переведи письмо на английский, сохрани термины"),
    ("code-explanation", "Объясни рекурсию и дай задачу на алгоритмы для собеседования"),
    ("academic-writing", "Отшлифуй английский текст научной статьи для журнала"),
)

#: English asks, pinned on the **full** catalog only. Descriptions are bilingual with the
#: Russian phrase first (ADR-0036): the product is asked in Russian, and the compressed
#: catalog keeps the head of each description, so an English ask loses the English half
#: once compression caps it. English routing is still pinned — at full length and in the
#: top-2 the hydration actually loads — but claiming parity here would be a lie.
_EN_SCENARIOS: tuple[tuple[str, str], ...] = (
    ("code-explanation", "Teach me how decorators work in Python, give me practice"),
    ("code-explanation", "Explain binary search and give me an exercise"),
    ("academic-writing", "Polish the academic English of my paper abstract"),
)

#: An ask with no owner on purpose: the security-review pack was deleted on 2026-12-07
#: (provenance not confirmed), and no remaining skill claims OWASP/SQL-injection work. The
#: selector must stay silent rather than answer with a neighbour like `academic-writing`.
#: When a provenance-clean security pack lands, this test fails — that is the signal to
#: replace it with a normal scenario row.
_UNOWNED_ASKS: tuple[str, ...] = ("Проверь код на SQL-инъекции и уязвимости по OWASP",)


@pytest.fixture(scope="module")
def catalog() -> FilesystemSkillCatalog:
    assert _PRODUCT_ROOT.is_dir(), f"product skills root missing: {_PRODUCT_ROOT}"
    return FilesystemSkillCatalog(("skills/procedural",), base_dir=_PRODUCT_ROOT.parents[1])


def test_catalog_budget_lists_every_skill(catalog: FilesystemSkillCatalog) -> None:
    budget = SkillsConfig.model_fields["catalog_max_chars"].default
    text = catalog.format_catalog(max_chars=budget)
    missing = [s.name for s in catalog.list_summaries() if s.name not in text]
    assert not missing, (
        f"catalog budget {budget} cuts {missing} — shorten descriptions or raise the budget "
        "deliberately; a truncated catalog is a silent capability loss"
    )


def test_catalog_compresses_instead_of_dropping_skills(tmp_path: Path) -> None:
    """Growth is paid in description length, not in lost skills (2026-11-21).

    Regression: ``format_catalog`` stopped at the first line that did not fit, so every
    later skill became unreachable for the whole process while the catalog still looked
    healthy. With 60 scenarios the budget must be met by clipping descriptions.
    """
    for index in range(60):
        _write_skill(
            tmp_path,
            f"scenario-{index:02d}",
            description=(
                "Use when the ask matches this scenario; " + "Триггеры: ответ, структура, разделы, таблица, список. " * 4
            ),
        )
    catalog = FilesystemSkillCatalog((str(tmp_path),), base_dir=tmp_path)

    text = catalog.format_catalog(max_chars=4_000)

    assert len(text) <= 4_000
    missing = [summary.name for summary in catalog.list_summaries() if summary.name not in text]
    assert not missing, f"compression dropped {missing}"
    assert "scenario-59" in text, "the alphabetically last skill must still be listed"
    assert "…" in text, "growth must be paid by clipping, and the clip must be visible"


def test_catalog_announces_an_overflow_instead_of_hiding_it(tmp_path: Path) -> None:
    """When even the shortest compression cannot fit, the loss is counted out loud."""
    for index in range(400):
        _write_skill(
            tmp_path,
            f"scenario-{index:03d}",
            description="Use when the ask matches this scenario. Триггеры: ответ, структура.",
        )
    catalog = FilesystemSkillCatalog((str(tmp_path),), base_dir=tmp_path)

    text = catalog.format_catalog(max_chars=4_000)

    assert len(text) <= 4_000
    assert "omitted by catalog budget" in text
    assert "scenario-000" in text
    assert "scenario-399" not in text, "the overflow line must replace the tail, not blur it"

    # The line the caller reads must round-trip: hydration decides whether to search the
    # full index from this count, so a format the parser misses disables the fallback.
    listed = sum(1 for line in text.splitlines() if line.startswith("- scenario-"))
    assert catalog_overflow_count(text) == 400 - listed


def test_a_complete_catalog_reports_no_loss(catalog: FilesystemSkillCatalog) -> None:
    assert catalog_overflow_count(catalog.format_catalog(max_chars=_FULL_CATALOG)) == 0


def test_every_product_skill_lints_clean() -> None:
    for skill_md in sorted(_PRODUCT_ROOT.glob("*/SKILL.md")):
        raw = skill_md.read_text(encoding="utf-8")
        result = lint_skill_markdown(raw, expected_name=skill_md.parent.name)
        assert result.ok, f"{skill_md.parent.name}: {result.errors}"


def test_a_split_skill_stays_readable_in_full_and_starts_with_its_rules(
    catalog: FilesystemSkillCatalog,
) -> None:
    """A skill split into ``SKILL.md`` + ``reference.md`` must fit the L3 reader budget.

    The split exists so the rules stay in the body and the examples move out. Two ways that
    promise breaks silently: the body is served *after* the reference (the in-turn hydration
    keeps only the first few thousand characters, so the rules drop out of the window), or
    body + reference exceed ``SKILLS_REFERENCE_MAX_CHARS`` (the tail — usually the examples
    the split was made for — is cut). ``skills-lock.json`` hashes only ``SKILL.md``, so this
    test is the gate on ``reference.md`` size.
    """
    cap = SkillsConfig.model_fields["reference_max_chars"].default
    split = [summary for summary in catalog.list_summaries() if summary.has_reference]
    assert split, "no split skill found — the gate would pass vacuously"
    for summary in split:
        skill_md = _PRODUCT_ROOT / summary.name / "SKILL.md"
        body = parse_skill_frontmatter(skill_md.read_text(encoding="utf-8")).body.strip()
        doc = catalog.get_reference(summary.name)
        assert doc is not None
        assert doc.kind == "reference"
        assert doc.content.startswith(body), f"{summary.name}: the rules body must come first"
        assert not doc.truncated, (
            f"{summary.name}: body + reference is {len(doc.content)} chars, over the {cap}-char "
            "reader cap; trim reference.md or its examples become unreachable"
        )


def test_every_product_skill_frontmatter_is_product_valid() -> None:
    """Kimi-style skills carry ``type`` and no semver; the product catalog needs both."""
    for skill_md in sorted(_PRODUCT_ROOT.glob("*/SKILL.md")):
        parsed = parse_skill_frontmatter(skill_md.read_text(encoding="utf-8"))
        assert parsed.name == skill_md.parent.name
        assert parsed.version.count(".") == 2
        assert parsed.description


@pytest.mark.parametrize("expected,ask", _SCENARIOS)
def test_scenario_ask_selects_its_skill(catalog: FilesystemSkillCatalog, expected: str, ask: str) -> None:
    entries = parse_skill_catalog_entries(catalog.format_catalog(max_chars=_FULL_CATALOG))
    picked = select_skills_by_overlap(ask, entries, limit=2)
    assert picked, f"no skill selected for {ask!r}"
    assert picked[0] == expected, f"{ask!r} → {picked}, expected {expected} first"


@pytest.mark.parametrize("ask", _UNOWNED_ASKS)
def test_an_ask_with_no_owner_selects_nothing(catalog: FilesystemSkillCatalog, ask: str) -> None:
    """No skill pretends to own an ask whose pack was removed: silence beats a neighbour."""
    entries = parse_skill_catalog_entries(catalog.format_catalog(max_chars=_FULL_CATALOG))
    assert select_skills_by_overlap(ask, entries, limit=2) == ()


@pytest.mark.parametrize("expected,ask", _EN_SCENARIOS)
def test_english_ask_selects_its_skill_at_full_length(catalog: FilesystemSkillCatalog, expected: str, ask: str) -> None:
    """Latin is not stemmed (``select._stem`` keeps the token), so the English half of a
    bilingual description must carry base forms: ``polish``/``edit``, not ``Polishes``.
    Before that, the ask went to a neighbour skill — measured in ADR-0036.
    """
    entries = parse_skill_catalog_entries(catalog.format_catalog(max_chars=_FULL_CATALOG))
    picked = select_skills_by_overlap(ask, entries, limit=2)
    assert picked[0] == expected, f"{ask!r} → {picked}, expected {expected} first"


@pytest.mark.parametrize("expected,ask", _EN_SCENARIOS)
def test_english_ask_survives_the_production_budget_in_the_hydrated_pair(
    catalog: FilesystemSkillCatalog,
    expected: str,
    ask: str,
) -> None:
    """Under the 8000-char budget the intended skill must stay in the top-2 the turn loads.

    The compressed row keeps only the head of the Russian-first description, so an English
    ask can lose the English half and rank behind a neighbour. The hydration still carries
    the rules when the skill is second, which is the bar this test holds.
    """
    compressed = parse_skill_catalog_entries(catalog.format_catalog(max_chars=8_000, query=ask))
    picked = select_skills_by_overlap(ask, compressed, limit=2)
    assert expected in picked, f"{ask!r} → {picked} at the production budget, {expected} missing"


@pytest.mark.parametrize("expected,ask", _SCENARIOS)
def test_relevance_compression_never_reroutes_the_selector(
    catalog: FilesystemSkillCatalog,
    expected: str,
    ask: str,
) -> None:
    """The catalog the ask receives must select exactly what the full catalog selects.

    The budget is spent relevance-first: entries this ask touches keep a rich description,
    the rest keep a stub (ADR-0015). If compression could change the answer here, the
    prompt would silently disagree with the selector — the same class of defect as the
    Latin-only tokenizer, only quieter.

    The budget is the production default (ADR-0036): the catalog grew from 16 to 81 skills
    when the Kimi packs were imported, and 8000 is the measured floor that keeps every
    scenario above routing to the same skill — at 6000 one scenario already flips.
    """
    full = parse_skill_catalog_entries(catalog.format_catalog(max_chars=_FULL_CATALOG))
    # A budget this catalog cannot meet at full length (~20 800 chars), so tiering runs.
    compressed_text = catalog.format_catalog(max_chars=8_000, query=ask)
    compressed = parse_skill_catalog_entries(compressed_text)

    assert len(compressed) == len(full), "compression must not drop an entry"
    assert len(compressed_text) <= 8_000
    assert select_skills_by_overlap(ask, compressed, limit=2) == select_skills_by_overlap(ask, full, limit=2)
    assert select_skills_by_overlap(ask, compressed, limit=2)[0] == expected


def test_uniform_fallback_still_lists_every_skill(catalog: FilesystemSkillCatalog) -> None:
    """Below the relevance tier's floor routing may drift, but relevance still leads.

    At the smallest legal budget only one row fits; the row that survives must be the
    skill the ask points at, and the loss must be counted out loud rather than hidden.
    """
    text = catalog.format_catalog(max_chars=400, query="Составь возражение на заявление")

    assert "document-drafting" in text, "the relevant skill must survive the floor"
    first_bullet = next(line for line in text.splitlines() if line.startswith("- "))
    assert first_bullet.startswith("- document-drafting"), "relevance still leads the list"
    assert "omitted by catalog budget" in text


def test_relevant_entries_survive_with_a_richer_description(tmp_path: Path) -> None:
    """The skill the ask points at must be the one that keeps its routing sentence."""
    for index in range(60):
        _write_skill(
            tmp_path,
            f"filler-{index:02d}",
            description="Use when the ask matches this filler scenario. Триггеры: ответ, структура.",
        )
    _write_skill(
        tmp_path,
        "meeting-minutes",
        description=(
            "Нужен протокол совещания с решениями, поручениями и сроками. "
            "Do NOT use for a free-form summary of a call transcript."
        ),
    )
    catalog = FilesystemSkillCatalog((str(tmp_path),), base_dir=tmp_path)

    text = catalog.format_catalog(max_chars=4_000, query="Сделай протокол совещания с решениями")

    lines = {line.split(":")[0].lstrip("- ").strip(): line for line in text.splitlines() if line.startswith("- ")}
    assert "поручениями" in lines["meeting-minutes"], "the relevant skill lost its routing sentence"
    filler = next(line for name, line in lines.items() if name.startswith("filler-"))
    assert "поручениями" not in filler
    assert len(filler) < len(lines["meeting-minutes"]), "irrelevant entries must be the short ones"
    assert text.index("meeting-minutes") < text.index("filler-00"), "relevance leads the catalog"
