"""Coverage is two measured lines, and an unknown size never gets a denominator.

Owner decision 2026-11-21. The previous single line "Прочитано: N из M" printed
``units_read`` as the total whenever the reader could not measure the source, so a docx
without pagination always read as fully read. These tests pin the split:

* ``coverage.read`` — ``units_read``/``units_total``, noun by ``unit_kind``;
* ``coverage.evidence`` — ``findings_with_evidence``/``findings_total``;
* ``units_total is None`` → ``coverage.size_unknown`` with no ``{total}`` at all.

Mutation contract: make ``coverage_read_line`` fall back to ``units_read`` for the total
again, and ``test_an_unmeasured_size_never_prints_a_denominator`` turns red.
"""

from __future__ import annotations

import pytest

from palatium_ai.application.agents.formatter.coverage_lines import (
    coverage_evidence_line,
    coverage_read_line,
)
from palatium_ai.domain.agents.evidence import Coverage


def _coverage(
    *,
    unit_kind: str = "page",
    units_total: int | None = 4,
    units_read: int = 3,
    findings_total: int = 2,
    findings_with_evidence: int = 1,
) -> Coverage:
    return Coverage(
        unit_kind=unit_kind,  # type: ignore[arg-type]
        units_total=units_total,
        units_read=units_read,
        findings_total=findings_total,
        findings_with_evidence=findings_with_evidence,
        requirements_total=0,
        requirements_met=0,
    )


def test_pages_use_the_page_noun() -> None:
    assert coverage_read_line(_coverage(), locale="ru-RU") == "Прочитано: 3 из 4 страниц."
    assert coverage_read_line(_coverage(), locale="en-US") == "Read: 3 of 4 pages."


@pytest.mark.parametrize("unit_kind", ("sheet", "paragraph", "section"))
def test_non_paginated_kinds_use_the_unit_noun(unit_kind: str) -> None:
    assert coverage_read_line(_coverage(unit_kind=unit_kind), locale="ru-RU") == "Прочитано: 3 из 4 фрагментов."


def test_an_unmeasured_size_never_prints_a_denominator() -> None:
    """The mutation guard: no ``units_read`` substituted for a total the reader never saw."""
    line = coverage_read_line(_coverage(units_total=None), locale="ru-RU")

    assert line == "Прочитано: 3 — объём источника не определён."
    assert "из" not in line
    assert "4" not in line
    assert "3 из 3" not in line


def test_a_measured_empty_source_is_not_unknown() -> None:
    """``units_total == 0`` is a measurement, unlike ``None`` — it keeps its denominator."""
    assert coverage_read_line(_coverage(units_total=0, units_read=0), locale="ru-RU") == "Прочитано: 0 из 0 страниц."


def test_evidence_is_its_own_axis() -> None:
    line = coverage_evidence_line(_coverage(), locale="ru-RU")

    assert line == "Пунктов с дословным подтверждением: 1 из 2."
    assert "Прочитано" not in line, "the evidence axis must not restate the read axis"


def test_no_findings_means_no_evidence_line() -> None:
    """``0 of 0`` would be a division dressed as a measurement; the verdict says 0 findings."""
    assert coverage_evidence_line(_coverage(findings_total=0, findings_with_evidence=0), locale="ru-RU") == ""


def test_the_third_locale_carries_the_same_semantics() -> None:
    """Kk ships as draft copy for a native reviewer; the contract is the same three axes."""
    coverage = _coverage()

    assert coverage_read_line(coverage, locale="kk-KZ") == "Оқылды: 3 / 4 бет."
    assert coverage_evidence_line(coverage, locale="kk-KZ") == "Дәл дәйектелген тармақтар: 1 / 2."
    assert coverage_read_line(_coverage(units_total=None), locale="kk-KZ") == "Оқылды: 3 — дереккөз көлемі анықталмаған."


def test_unknown_locale_paints_no_line_instead_of_english() -> None:
    """Same rule as ``grounded_render``: no English fallback inside a Han answer."""
    assert coverage_read_line(_coverage(), locale="zh-CN") == ""
    assert coverage_evidence_line(_coverage(), locale="zh-CN") == ""


def test_trust_lines_never_borrow_the_script_family_language() -> None:
    """UI copy keeps its family fallback (uk→ru, de→en); a measured guarantee does not.

    A trust line is reviewed per locale. ``de`` borrowing English "Read: 3 of 4 pages",
    or ``uk`` borrowing Russian "Прочитано", would be an unreviewed promise inside the
    answer — so the key must be absent until a human adds it. ``kk`` keeps its own copy.
    """
    assert coverage_read_line(_coverage(), locale="de-DE") == ""
    assert coverage_evidence_line(_coverage(), locale="fr-FR") == ""
    assert coverage_read_line(_coverage(), locale="uk-UA") == ""
    assert coverage_read_line(_coverage(), locale="be-BY") == ""
    assert coverage_read_line(_coverage(), locale="kk-KZ") == "Оқылды: 3 / 4 бет."
