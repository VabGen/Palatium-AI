# src/palatium_ai/application/agents/formatter/coverage_lines.py

"""Measured coverage as two separate user-facing lines (owner decision 2026-11-21).

One line used to carry both measurements — "Прочитано: N из M" — and when the reader could
not measure the source size the same line printed ``units_read`` as the denominator. That
is a made-up measurement dressed as a measured one: a docx without pagination read to the
end rendered "Прочитано: 12 из 12", which the reader never measured.

Coverage is therefore split by axis, and each axis is allowed to say "I do not know":

* ``coverage.read`` — ``units_read`` of ``units_total``; the noun follows ``unit_kind``
  (``pages`` for paginated sources, ``units`` otherwise). ``units_total is None`` switches
  the line to ``coverage.size_unknown``, which never prints a denominator.
* ``coverage.evidence`` — ``findings_with_evidence`` of ``findings_total``.

Both builders return ``""`` when the locale has no copy: the caller then paints no line
instead of an English fallback inside a non-Latin answer (the rule ``grounded_render``
already follows). Neither builder invents a number — every value comes from ``Coverage``.
"""

from __future__ import annotations

from palatium_ai.application.agents.formatter import messages as _messages
from palatium_ai.domain.agents.evidence import Coverage

#: Unit kinds that count pages. Every other kind (sheet/paragraph/section) counts "units":
#: one key per axis is the contract, not one key per ``CoverageUnit`` member.
_PAGE_UNITS: frozenset[str] = frozenset({"page"})


def coverage_read_line(coverage: Coverage, *, locale: str, user_text: str = "") -> str:
    """How much of the source was read — or a statement that its size is unknown."""
    if coverage.units_total is None:
        unknown = _line(locale, "coverage_size_unknown", user_text)
        if not unknown:
            return ""
        return _format_line(unknown, locale=locale, read=coverage.units_read)
    key = "coverage_read_pages" if coverage.unit_kind in _PAGE_UNITS else "coverage_read_units"
    template = _line(locale, key, user_text)
    if not template:
        return ""
    return _format_line(template, locale=locale, read=coverage.units_read, total=coverage.units_total)


def coverage_evidence_line(coverage: Coverage, *, locale: str, user_text: str = "") -> str:
    """How many findings carry verbatim evidence — the axis I1 is enforced on.

    No findings means no evidence axis: "0 of 0" would be a division dressed as a
    measurement, and the verdict already states that nothing was confirmed.
    """
    if coverage.findings_total <= 0:
        return ""
    template = _line(locale, "coverage_evidence", user_text)
    if not template:
        return ""
    return _format_line(
        template,
        locale=locale,
        with_evidence=coverage.findings_with_evidence,
        total=coverage.findings_total,
    )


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


__all__ = ["coverage_evidence_line", "coverage_read_line"]
