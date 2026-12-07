"""Golden: required grounding either answers with an anchor or says it cannot (I2).

The audit trace this pins: a fluent paragraph about a contract the worker never quoted, with a
high self-reported confidence. The rule is narrow on purpose — an ask that needs the user's own
data must be answered from that data or not at all — and it does not touch turns that may answer
from general knowledge (``grounding="optional"``), which keeps the gate from becoming a mute
button on the assistant.

No model is called: the seam is deterministic and the refusal copy is a fixed two-locale map.
"""

from __future__ import annotations

from uuid import uuid4

from palatium_ai.application.agents.formatter.messages import localized_message
from palatium_ai.application.orchestration.selectors import decide_after_worker
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult


def _coverage(*, findings: int) -> Coverage:
    return Coverage(
        unit_kind="page",
        units_total=6,
        units_read=6,
        findings_total=findings,
        findings_with_evidence=findings,
        requirements_total=0,
        requirements_met=0,
    )


def _prose_over_nothing() -> WorkerResult:
    """The defect: an answer whose own citation list is empty."""
    return WorkerResult(
        status="no_evidence",
        missing=("evidence_quotes_not_verbatim",),
        coverage=_coverage(findings=0),
    )


def _anchored() -> WorkerResult:
    return WorkerResult(
        status="success",
        findings=(
            Finding(
                claim="Срок хранения не указан",
                kind="gap",
                evidence=(Evidence(attachment_id=uuid4(), page=2, quote="Срок хранения в договоре не указан."),),
            ),
        ),
        coverage=_coverage(findings=1),
    )


def test_required_grounding_refuses_prose_over_nothing() -> None:
    assert decide_after_worker(_prose_over_nothing(), grounding="required") == "honest_refusal"


def test_required_grounding_answers_when_a_quote_is_verified() -> None:
    assert decide_after_worker(_anchored(), grounding="required") == "answer"


def test_an_optional_ask_may_still_answer_from_general_knowledge() -> None:
    """The gate is about needing the user's data — not about forbidding knowledge."""
    assert decide_after_worker(_prose_over_nothing(), grounding="optional") == "answer"


def test_the_refusal_is_copy_in_both_locales_and_blames_no_file() -> None:
    for locale in ("ru-RU", "en-US"):
        text = localized_message(locale, "grounding_required_no_evidence", user_text="что в файле?")
        assert text, f"no refusal copy for {locale}"
        lowered = text.lower()
        # I7: "empty/damaged file" is a measurement, not an excuse. The refusal must not claim it.
        assert "пуст" not in lowered
        assert "поврежд" not in lowered
        assert "empty" not in lowered
        assert "damaged" not in lowered


def test_the_coverage_lines_are_format_templates_not_sentences() -> None:
    """Numbers are filled from the reader's measurement; the templates themselves carry none."""
    for locale in ("ru-RU", "en-US", "kk-KZ"):
        pages = localized_message(locale, "coverage_read_pages", user_text="что в файле?")
        assert "{read}" in pages, f"no read/total template for {locale}"
        assert "{total}" in pages
        assert pages.format(read=3, total=4)
        # P7 (owner 2026-12-06): non-paginated formats get a sentence, never a ratio.
        partial = localized_message(locale, "coverage_partial_document", user_text="что в файле?")
        assert partial, f"no partial-read sentence for {locale}"
        assert "{total}" not in partial
        # P7-1E: the "N of M" evidence ratio is not copy any more.
        assert localized_message(locale, "coverage_evidence", user_text="что в файле?") == ""
        # P7: a paragraph ratio dressed as coverage is not copy any more either.
        assert localized_message(locale, "coverage_read_units", user_text="что в файле?") == ""
        assert localized_message(locale, "coverage_size_unknown", user_text="что в файле?") == ""


def test_the_merged_coverage_line_is_gone() -> None:
    """Mutation guard: the single "N из M" line mixed two axes and is not copy any more."""
    for locale in ("ru-RU", "en-US", "kk-KZ"):
        assert localized_message(locale, "coverage_measured", user_text="что в файле?") == ""
