# src/palatium_ai/application/agents/formatter/coverage_lines.py

"""Measured coverage as one user-facing line (owner decision 2026-11-21, P7 2026-12-06).

Two rounds of the same defect live here, and both were about *claiming a measurement*.

Round 1 — the made-up denominator. One line carried both measurements — "Прочитано: N из
M" — and when the reader could not measure the source size the same line printed
``units_read`` as the denominator. A docx without pagination read to the end rendered
"Прочитано: 12 из 12", which the reader never measured.

Round 2 — the unit was the answer's paragraphs, not the source's pages (P7). Numbers are
now painted only when the unit is a **real page** measured by the parser's pagination, and
only for a **partial** read: a full read has no limit to report, so it says nothing rather
than congratulating itself. Every other case — a docx, a spreadsheet, an unknown size — is
a sentence, not a ratio: «Просмотрена часть документа». An "N of M" over paragraphs is a
metric about our own processing, and the person did not ask for it (P7-1E).

There is no "findings with verbatim evidence: N of M" axis either: that ratio is internal
QA bookkeeping.

The builder returns ``""`` when the locale has no copy: the caller then paints no line
instead of an English fallback inside a non-Latin answer (the rule ``grounded_render``
already follows). The builder invents no number — every value comes from ``Coverage``.
"""

from __future__ import annotations

from palatium_ai.application.agents.formatter import messages as _messages
from palatium_ai.domain.agents.evidence import Coverage

#: Unit kinds that count real pages. Only the parser's own pagination (PDF page count /
#: OCR page split) produces this kind; paragraph/section/sheet are *not* pages and must
#: never speak in page numbers (P7 owner decision 2026-12-06).
_PAGE_UNITS: frozenset[str] = frozenset({"page"})


def coverage_read_line(
    coverage: Coverage,
    *,
    locale: str,
    user_text: str = "",
    read_complete: bool | None = None,
) -> str:
    """How much of the source was read — a number only for measured pages, only if partial.

    ``read_complete`` is the reader's own statement about the slices it planned, and it is
    the *only* input that decides whether a line exists at all:

    * ``True`` — every planned slice was inspected. A full read has no limit to report, so
      it says nothing instead of congratulating itself with "4 из 4".
    * ``False`` — a limit exists. Paginated sources say how many pages were read (a real
      page count from the parser, plus the answer's own page total); every other format
      says «Просмотрена часть документа», because the counts we hold are paragraphs and a
      ratio of paragraphs is a fact about our processing, not about the document.
    * ``None`` — the reader did not state it. Silence: an unmeasured limit is not a limit.
      This is the same fail-closed rule as ``_missing_scope``… except there silence would
      license a *false* absence claim, so it resolves to ``partial_read``; here silence can
      only produce a false *limit*, so it produces nothing.
    """
    if read_complete is not True:
        if read_complete is None:
            return ""
        if coverage.unit_kind in _PAGE_UNITS:
            total = coverage.units_total
            if total is not None and 0 < coverage.units_read < total:
                template = _line(locale, "coverage_read_pages", user_text)
                if template:
                    return _format_line(template, locale=locale, read=coverage.units_read, total=total)
        # A partial read of a non-paginated source, or a paginated one whose total we did
        # not measure: a sentence, never a ratio.
        return _line(locale, "coverage_partial_document", user_text)
    return ""


def _format_line(template: str, *, locale: str, **values: int) -> str:
    """Format one catalogue row; a broken row is a missing line, not a dead turn (C16).

    A lost placeholder, a positional stub or an unbalanced brace in one locale used to
    raise out of the renderer. The contract for missing copy is already "paint nothing"
    (``coverage_*`` returns ``""``), so a broken row joins it and is counted as
    ``missing`` — the parity gate is what must fail, not the user's turn.
    """
    try:
        return template.format(**values)
    except KeyError, IndexError, ValueError:
        from palatium_ai.core.observability.metrics import agent_metrics

        agent_metrics.record_i18n_message(outcome="missing", lang=locale.split("-")[0][:8] or "other")
        return ""


def _line(locale: str, key: str, user_text: str) -> str:
    """Lookup through the module attribute so a patched catalog stays patchable."""
    return _messages.localized_message(locale, key, user_text=user_text)


__all__ = ["coverage_read_line"]
