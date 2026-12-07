"""Coverage is one measured line, painted only where a measurement exists.

Owner decision 2026-11-21 split the line by axis so an unmeasured size never got a
denominator. P7 (owner decision 2026-12-06) tightened it further:

* numbers only for a **real page** unit (the parser's pagination, PDF/OCR) and only while
  the read is **partial** — a full read has no limit to report;
* every non-paginated format (docx, xlsx, plain text) says «Просмотрена часть документа»
  instead of a ratio, because the only counts we hold are paragraphs and an "N of M
  fragments" is a fact about our chunking, not about the document;
* the read-completeness statement is the switch, not the counts: ``True`` → no line,
  ``False`` → the partial line, ``None`` → nothing (an unmeasured limit is not a limit).

Mutation contract: drop the ``read_complete`` gate and
``test_a_full_read_paints_no_line`` / ``test_an_unstated_read_paints_no_line`` turn red;
let a non-page unit through the ratio branch and
``test_non_paginated_formats_never_print_a_ratio`` turns red.
"""

from __future__ import annotations

import pytest

from palatium_ai.application.agents.formatter.coverage_lines import coverage_read_line
from palatium_ai.application.agents.formatter.messages import localized_message
from palatium_ai.application.i18n import DECLARED_LOCALES
from palatium_ai.domain.agents.evidence import Coverage


def _coverage(
    *,
    unit_kind: str = "page",
    units_total: int | None = 10,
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


def test_a_partial_page_read_shows_the_measured_counts() -> None:
    line = coverage_read_line(_coverage(), locale="ru-RU", read_complete=False)

    assert line == "Прочитано: 3 из 10 страниц."
    assert coverage_read_line(_coverage(), locale="en-US", read_complete=False) == "Read: 3 of 10 pages."


def test_a_full_read_paints_no_line() -> None:
    """«4 из 4» is not a limit — a full read says nothing instead of congratulating itself."""
    assert coverage_read_line(_coverage(units_read=10), locale="ru-RU", read_complete=True) == ""
    assert coverage_read_line(_coverage(units_total=4, units_read=4), locale="ru-RU", read_complete=True) == ""


def test_an_unstated_read_paints_no_line() -> None:
    """Unknown completeness cannot invent a limit: silence, not a guessed ratio."""
    assert coverage_read_line(_coverage(), locale="ru-RU", read_complete=None) == ""
    assert coverage_read_line(_coverage(), locale="ru-RU") == ""


@pytest.mark.parametrize("unit_kind", ("sheet", "paragraph", "section"))
def test_non_paginated_formats_never_print_a_ratio(unit_kind: str) -> None:
    """A docx has no pages: «3 из 10 фрагментов» would be our chunking, not its content."""
    line = coverage_read_line(_coverage(unit_kind=unit_kind), locale="ru-RU", read_complete=False)

    assert line == "Просмотрена часть документа."
    assert not any(char.isdigit() for char in line)


def test_a_partial_read_without_a_page_total_still_says_partial() -> None:
    """A paginated body whose total we did not measure cannot carry a ratio — but it is part."""
    line = coverage_read_line(_coverage(units_total=None, units_read=3), locale="ru-RU", read_complete=False)

    assert line == "Просмотрена часть документа."
    assert "3" not in line


def test_a_contradictory_full_count_on_a_partial_read_keeps_the_word_not_the_ratio() -> None:
    """The reader says a limit exists; the counts say the answer covered everything.

    The statement wins: publishing "10 из 10" under a partial read would assert a
    completeness the reader just denied.
    """
    assert coverage_read_line(_coverage(units_read=10), locale="ru-RU", read_complete=False) == "Просмотрена часть документа."


def test_the_partial_copy_exists_in_every_shipped_locale() -> None:
    """Symmetry: one reviewable sentence per locale, no English borrowing in a non-Latin one."""
    for locale in DECLARED_LOCALES:
        assert localized_message(locale, "coverage_partial_document", user_text="что в файле?"), locale
        assert coverage_read_line(_coverage(unit_kind="paragraph"), locale=locale, read_complete=False), locale


def test_the_page_ratio_exists_in_every_shipped_locale() -> None:
    for locale in DECLARED_LOCALES:
        line = coverage_read_line(_coverage(), locale=locale, read_complete=False)
        assert "3" in line, (locale, line)
        assert "10" in line, (locale, line)


def test_unknown_locale_paints_no_line_instead_of_english() -> None:
    """Same rule as ``grounded_render``: no English fallback inside a Han answer."""
    assert coverage_read_line(_coverage(), locale="xx-XX", read_complete=False) == ""


@pytest.mark.parametrize("locale", ("ru-RU", "en-US", "kk-KZ", "de-DE"))
def test_the_evidence_ratio_is_not_copy(locale: str) -> None:
    """P7-1E: «Findings with verbatim evidence: N of M» is bookkeeping, not a sentence.

    The key is deleted from every catalog, so no renderer can paint an "N of M" metric —
    and a locale that never had it cannot borrow one through the fallback chain either.
    """
    assert localized_message(locale, "coverage_evidence", user_text="что в файле?") == ""
    assert localized_message(locale, "coverage_read_units", user_text="что в файле?") == ""
    assert localized_message(locale, "coverage_size_unknown", user_text="что в файле?") == ""
