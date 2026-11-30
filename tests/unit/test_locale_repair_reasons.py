# tests/unit/test_locale_repair_reasons.py

"""Locale-repair guard suite, commit 2 (F1/F2): the repair may fail, never lose the answer.

Three contracts of the F1/F2 change:

* **A lossy block is never sent.** ``document_to_markdown`` turns a chart into a table and
  a widget into a text line, so a rewrite of such a document would silently downgrade the
  answer. The repair returns the document untouched and counts
  ``outcome="skipped_unsupported_block"``.
* **The answer's measurements survive the rewrite.** ``align_formatter_meta`` runs on the
  re-parsed document, so confidence would fall to the pipeline floor, ``source_refs`` and
  ``citations`` would be erased and ``interaction`` recomputed. Those fields describe the
  answer, not the model's wording, so they are carried from the pre-repair document.
* **A dropped anchor is not cosmetic.** If the rewrite loses or invents a ``[n]``, the
  claim no longer points at its measured source (I3): the valid document is kept, the loss
  is counted as ``failed_kept_document`` and the log names the check (``marker_set`` /
  ``parse_error``).

The order guard (A), the per-sentence guard (C) and the marker-form guard live in
``test_locale_repair_anchors.py`` and ship in the same commit (the anchor PR was cancelled).
"""

from __future__ import annotations

import pytest

from palatium_ai.application.agents.formatter import repair
from palatium_ai.application.agents.formatter.config import FORMATTER_CONFIG
from palatium_ai.application.agents.formatter.notices import PROVENANCE_UNVERIFIED_KEY
from palatium_ai.application.i18n import catalog_template
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import (
    CalloutBlock,
    ChartBlock,
    ContentBlock,
    ContentDocument,
    ParagraphBlock,
    WidgetBlock,
)
from palatium_ai.domain.content.content_document import ChartSeries
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion
from tests.unit._locale_repair_helpers import (
    ATTACHMENT_REF,
    CITATION,
    StubHarness,
    russian,
    task,
    two_claims,
)


@pytest.mark.parametrize(
    "unsupported",
    (
        ChartBlock(
            kind="bar",
            labels=("Q1",),
            series=(ChartSeries(name="A", values=(1.0,)),),
        ),
        WidgetBlock(kind="table", ref_id="w-1", title="Таблица", href="https://example.com/x"),
    ),
    ids=("chart", "widget"),
)
@pytest.mark.asyncio()
async def test_a_lossy_block_is_never_sent_to_the_repair(unsupported: ContentBlock) -> None:
    """Mutation: drop the ``_has_unsupported_block`` guard → the rewrite downgrades the block."""
    from palatium_ai.core.observability.metrics import agent_metrics

    document = russian(ParagraphBlock(text="Договор действует одиннадцать месяцев."), unsupported)
    harness = StubHarness([LLMCompletion(content="## Facts\n\nDone.", model="test")])
    before = agent_metrics.formatter_locale_repair_count("skipped_unsupported_block")

    returned = await repair.maybe_repair_locale(
        harness=harness,  # type: ignore[arg-type]
        config=FORMATTER_CONFIG,
        messages=[ChatMessage(role="user", content="format this")],
        document=document,
        task_input=task(),
        max_tokens=1_024,
    )

    assert returned is document, "the document must be returned untouched, block for block"
    assert harness.calls == [], "no model call may be spent on a document it would downgrade"
    assert agent_metrics.formatter_locale_repair_count("skipped_unsupported_block") == before + 1


@pytest.mark.asyncio()
async def test_the_repair_preserves_meta_and_the_single_notice() -> None:
    """Mutation: drop ``_with_preserved_meta`` → confidence 0.85, no citations, no refs.

    The document is handed over *before* the boundary align on purpose: that is the state
    in which every field differs from what the re-parse would produce (0.9 vs the pipeline
    floor, a measured citation vs none, ``requires_review`` set by the renderer while the
    turn itself does not ask for it, an interaction the parser cannot see). Aligning first
    would mask the carry — the align would simply write the same values back.
    """
    document = russian(ParagraphBlock(text="Договор действует одиннадцать месяцев [1]."))
    document = document.model_copy(
        update={
            "meta": document.meta.model_copy(
                update={
                    "confidence": 0.9,
                    "requires_review": True,
                    "citations": (CITATION,),
                    "source_refs": (ATTACHMENT_REF,),
                    "interaction": "choice",
                }
            )
        }
    )
    task_input = task(requires_review=False, provenance="unverified")

    notice = catalog_template("en", PROVENANCE_UNVERIFIED_KEY)
    answer = f"> [!WARNING]\n> {notice}\n\n## Facts\n\nThe contract runs for eleven months [1]."
    harness = StubHarness([LLMCompletion(content=answer, model="test")])

    returned = await repair.maybe_repair_locale(
        harness=harness,  # type: ignore[arg-type]
        config=FORMATTER_CONFIG,
        messages=[ChatMessage(role="user", content="format this")],
        document=document,
        task_input=task_input,
        max_tokens=1_024,
    )

    assert returned.locale != "ru-RU", "the repair must actually have happened"
    assert returned.meta.confidence == 0.9
    assert returned.meta.requires_review is True
    assert returned.meta.citations == (CITATION,)
    assert returned.meta.source_refs == (ATTACHMENT_REF,)
    assert returned.meta.interaction == "choice"
    callouts = [block for block in returned.blocks if isinstance(block, CalloutBlock)]
    assert len(callouts) == 1, "an echoed notice is replaced, never duplicated"
    assert callouts[0].body == notice, "the notice is rendered once, by the boundary"


@pytest.mark.asyncio()
async def test_a_rewrite_that_keeps_the_markers_is_accepted() -> None:
    """The marker guard must not reject a faithful rewrite: same ``[n]`` set, new language."""
    document = russian(ParagraphBlock(text="Договор действует одиннадцать месяцев [1]."))
    harness = StubHarness(
        [LLMCompletion(content="The contract runs for eleven months [1].", model="test")],
    )

    returned = await repair.maybe_repair_locale(
        harness=harness,  # type: ignore[arg-type]
        config=FORMATTER_CONFIG,
        messages=[ChatMessage(role="user", content="format this")],
        document=document,
        task_input=task(),
        max_tokens=1_024,
    )

    assert returned is not document
    assert "[1]" in returned.blocks[0].text  # type: ignore[union-attr]


@pytest.mark.asyncio()
async def test_a_rewrite_that_drops_a_marker_keeps_the_valid_document() -> None:
    """Mutation: remove the ``_marker_set`` comparison → an unanchored claim would publish."""
    from palatium_ai.core.observability.metrics import agent_metrics

    document = russian(ParagraphBlock(text="Договор действует одиннадцать месяцев [1]."))
    harness = StubHarness(
        [LLMCompletion(content="The contract runs for eleven months.", model="test")],
    )
    before = agent_metrics.formatter_locale_repair_count("failed_kept_document")

    returned = await repair.maybe_repair_locale(
        harness=harness,  # type: ignore[arg-type]
        config=FORMATTER_CONFIG,
        messages=[ChatMessage(role="user", content="format this")],
        document=document,
        task_input=task(),
        max_tokens=1_024,
    )

    assert returned is document, "a lost anchor is not cosmetic — keep the measured document"
    assert agent_metrics.formatter_locale_repair_count("failed_kept_document") == before + 1


@pytest.mark.asyncio()
async def test_an_invented_canonical_marker_is_rejected() -> None:
    """A document that cited nothing may not come back citing ``[1]`` (marker_set)."""
    from palatium_ai.core.observability.metrics import agent_metrics

    document = russian(ParagraphBlock(text="Срок поставки — 10 дней."))
    harness = StubHarness([LLMCompletion(content="Delivery takes 10 days [1].", model="test")])
    before = agent_metrics.formatter_locale_repair_count("failed_kept_document")

    returned = await repair.maybe_repair_locale(
        harness=harness,  # type: ignore[arg-type]
        config=FORMATTER_CONFIG,
        messages=[ChatMessage(role="user", content="format this")],
        document=document,
        task_input=task(),
        max_tokens=1_024,
    )

    assert returned.blocks[0].text == "Срок поставки — 10 дней."  # type: ignore[union-attr]
    assert agent_metrics.formatter_locale_repair_count("failed_kept_document") == before + 1


# --- the refusal reason is a log field, not a metric label -----------------------------


def _rejection_case(reason: str) -> tuple[ContentDocument, str]:
    """(document, rewrite) refused by exactly this commit's check."""
    if reason == "marker_set":
        return (
            two_claims(),
            "Delivery takes 10 days [1].\n\nThe penalty is 0.1% per day of delay.",
        )
    if reason == "parse_error":
        return (two_claims(), "Битый ответ")
    raise AssertionError(f"reason {reason} belongs to the anchor suite")


@pytest.mark.parametrize("reason", ("parse_error", "marker_set"))
@pytest.mark.asyncio()
async def test_each_refusal_logs_its_reason_and_counts_failed_kept_document(
    reason: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reason is diagnostic on the log line; the metric stays the closed outcome.

    Each case is deliberately refused by a *different* check, so a shared helper that
    logged a constant reason (or the last branch reusing the first reason) fails here.
    The counter assertion pins that every rejection increments the same
    ``failed_kept_document`` series — no per-reason label sneaks into the metric.
    """
    from structlog.testing import capture_logs

    from palatium_ai.core.observability.metrics import agent_metrics

    document, rewrite = _rejection_case(reason)
    if reason == "parse_error":

        def _raise(_raw: str, _task_input: FormatterInput) -> ContentDocument:
            raise ValueError("broken rewrite")

        monkeypatch.setattr(repair, "markdown_to_content_document", _raise)

    harness = StubHarness([LLMCompletion(content=rewrite, model="test")])
    before = agent_metrics.formatter_locale_repair_count("failed_kept_document")

    with capture_logs() as logs:
        returned = await repair.maybe_repair_locale(
            harness=harness,  # type: ignore[arg-type]
            config=FORMATTER_CONFIG,
            messages=[ChatMessage(role="user", content="format this")],
            document=document,
            task_input=task(),
            max_tokens=1_024,
        )

    assert returned is document, "a refused rewrite always keeps the valid document"
    assert agent_metrics.formatter_locale_repair_count("failed_kept_document") == before + 1
    rejected = [entry for entry in logs if entry.get("reason") == reason]
    assert len(rejected) == 1, f"expected exactly one {reason} rejection, got {logs}"
    assert rejected[0]["event"] == "formatter.locale_repair_rejected"
    assert "outcome" not in rejected[0], "the outcome belongs to the counter, not the log"
    assert set(agent_metrics.formatter_locale_repair_labels()) <= {
        "repaired",
        "failed_kept_document",
        "skipped_budget",
        "skipped_unsupported_block",
    }, "the reason must never become a metric label"


def test_the_repair_outcomes_are_the_documented_closed_quadruple() -> None:
    """``slo.md`` promises four values; the axis and the emitted series must be exactly those."""
    from typing import get_args

    from palatium_ai.core.observability.metrics import agent_metrics
    from palatium_ai.domain.types import LocaleRepairOutcome

    documented = {"repaired", "failed_kept_document", "skipped_budget", "skipped_unsupported_block"}

    assert set(get_args(LocaleRepairOutcome)) == documented
    assert set(agent_metrics.formatter_locale_repair_labels()) <= documented
