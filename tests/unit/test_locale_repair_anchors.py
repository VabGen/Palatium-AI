# tests/unit/test_locale_repair_anchors.py

"""Locale-repair anchor suite (anchor PR): a ``[n]`` is bound to its claim, not just present.

Three checks extend the F1/F2 guard (``test_locale_repair_reasons.py``):

* **A — global order.** ``[1]`` on the delivery claim and ``[2]`` on the penalty claim is
  the measurement. Set equality used to pass a swap: both numbers present, each on the
  wrong quote (I3).
* **C — grouping by sentence.** Within one sentence the markers keep their count and
  order, and two anchored sentences may not merge/split: a cosmetic rewrite is no longer
  the document that was measured.
* **Form.** A padded ``[ 1 ]``, a zero-padded ``[01]``, a combined ``[1,2]`` or a full-width
  pair is a citation the client cannot turn into a cite chip: the claim would look sourced
  and point nowhere (I3).

The sentence splitter is intentionally simple, but it must not cut inside an abbreviation,
an initial or a decimal: those are not sentence ends in either language, and a split there
regroups the markers and refuses a faithful translation for no reason. Both sides are
pinned below: the positive cases where the pattern is kept across the translation, and the
three cases that used to be measured false refusals (``т.к.``, ``e.g.``, initials) and are
now accepted. The splitter's own rules — including its one documented deviation — live in
``tests/unit/test_locale_sentence_splitter.py``.
"""

from __future__ import annotations

import pytest

from palatium_ai.application.agents.formatter import repair
from palatium_ai.application.agents.formatter.config import FORMATTER_CONFIG
from palatium_ai.domain.content import ContentDocument, ParagraphBlock
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion
from tests.unit._locale_repair_helpers import StubHarness, run_repair, russian, task, two_claims

# --- A: the order *across* sentences is the anchor's identity -------------------------


@pytest.mark.asyncio()
async def test_a_marker_swap_between_two_claims_keeps_the_valid_document() -> None:
    """A: set equality passes this rewrite; only the global order sees it (I3).

    Both ``[1]`` and ``[2]`` are present, so the delivery claim now points at the
    penalty's quote. C's sentence multiset is also unchanged (``{[1], [2]}``), which is why
    the global order needs its own check.
    """
    from palatium_ai.core.observability.metrics import agent_metrics

    harness = StubHarness(
        [
            LLMCompletion(
                content=("Delivery takes 10 days [2].\n\nThe penalty is 0.1% per day of delay [1]."),
                model="test",
            )
        ],
    )
    before = agent_metrics.formatter_locale_repair_count("failed_kept_document")

    returned = await repair.maybe_repair_locale(
        harness=harness,  # type: ignore[arg-type]
        config=FORMATTER_CONFIG,
        messages=[ChatMessage(role="user", content="format this")],
        document=two_claims(),
        task_input=task(),
        max_tokens=1_024,
    )

    assert returned.blocks[0].text == "Срок поставки — 10 дней [1]."  # type: ignore[union-attr]
    assert agent_metrics.formatter_locale_repair_count("failed_kept_document") == before + 1


# --- C: within a sentence the markers keep their count and order -----------------------


@pytest.mark.asyncio()
async def test_a_marker_swap_inside_one_sentence_keeps_the_valid_document() -> None:
    """C: a swap inside a sentence keeps the global sequence but changes C's multiset."""
    from palatium_ai.core.observability.metrics import agent_metrics

    document = russian(ParagraphBlock(text="Срок — 10 дней [1], штраф — 0,1% [2]."))
    harness = StubHarness(
        [LLMCompletion(content="Delivery is 10 days [2], penalty is 0.1% [1].", model="test")],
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

    assert returned.blocks[0].text == "Срок — 10 дней [1], штраф — 0,1% [2]."  # type: ignore[union-attr]
    assert agent_metrics.formatter_locale_repair_count("failed_kept_document") == before + 1


@pytest.mark.asyncio()
async def test_merging_two_anchored_sentences_is_rejected_by_the_sentence_check() -> None:
    """C's own contract: the marker *grouping* by sentence is part of the measurement.

    The global sequence ``(1, 2)`` is unchanged, so A alone accepts this rewrite. C is
    strict on purpose: a cosmetic repair that restructures the sentences is no longer the
    document that was measured, even when each marker still sits in its own claim.
    """
    from palatium_ai.core.observability.metrics import agent_metrics

    harness = StubHarness(
        [LLMCompletion(content="Delivery takes 10 days [1], the penalty is 0.1% [2].", model="test")],
    )
    before = agent_metrics.formatter_locale_repair_count("failed_kept_document")

    returned = await repair.maybe_repair_locale(
        harness=harness,  # type: ignore[arg-type]
        config=FORMATTER_CONFIG,
        messages=[ChatMessage(role="user", content="format this")],
        document=two_claims(),
        task_input=task(),
        max_tokens=1_024,
    )

    assert returned.blocks[0].text == "Срок поставки — 10 дней [1]."  # type: ignore[union-attr]
    assert agent_metrics.formatter_locale_repair_count("failed_kept_document") == before + 1


# --- form: a citation the client cannot render as a chip -------------------------------


@pytest.mark.parametrize("marker", ("[ 1 ]", "[01]", "[1,2]", "\uff3b1\uff3d"))
@pytest.mark.asyncio()
async def test_a_non_canonical_citation_in_a_document_without_markers_is_rejected(marker: str) -> None:
    """The *canonical* pattern does not see these tokens, so only the form guard catches them.

    ``[1]`` (canonical) is a different case — an invented anchor — and is covered in the
    F1/F2 suite by ``test_an_invented_canonical_marker_is_rejected``. A full-width pair is
    passed as escaped characters so the guard sees the real glyph.
    """
    from palatium_ai.core.observability.metrics import agent_metrics

    document = russian(ParagraphBlock(text="Срок поставки — 10 дней."))
    harness = StubHarness(
        [LLMCompletion(content=f"Delivery takes 10 days {marker}.", model="test")],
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

    assert returned.blocks[0].text == "Срок поставки — 10 дней."  # type: ignore[union-attr]
    assert agent_metrics.formatter_locale_repair_count("failed_kept_document") == before + 1


@pytest.mark.asyncio()
async def test_a_prose_range_in_brackets_is_not_a_citation_marker() -> None:
    """False-positive control: ``[3 - 5]`` in prose is a range, not a broken anchor.

    The form guard fires only on citation *shapes*; a range the translation kept must not
    cost the answer its locale repair.
    """
    document = russian(ParagraphBlock(text="Срок — от 3 до 5 дней [1]."))
    harness = StubHarness(
        [LLMCompletion(content="The term is 3 - 5 days [1] (range [3 - 5]).", model="test")],
    )

    returned = await repair.maybe_repair_locale(
        harness=harness,  # type: ignore[arg-type]
        config=FORMATTER_CONFIG,
        messages=[ChatMessage(role="user", content="format this")],
        document=document,
        task_input=task(),
        max_tokens=1_024,
    )

    assert returned is not document, "a preserved canonical [1] and a prose range must pass"
    assert "range [3 - 5]" in returned.blocks[0].text  # type: ignore[union-attr]


# --- C's sentence splitter vs. real abbreviations --------------------------------------
#
# ``_SENTENCE_SPLIT`` finds *candidate* boundaries; ``_terminator_is_boundary`` decides
# which are real. That is right for prose and, since 2026-11-28, also for abbreviations,
# initials and decimals, so this block pins both sides: a faithful translation that keeps
# the abbreviation pattern must pass, and the three former false refusals are accepted.


@pytest.mark.parametrize(
    "russian_text,translated",
    (
        # «т.е.» and «i.e.» both split the sentence at the same place.
        (
            "Срок [1] — 3 дня, т.е. до пятницы [2].",
            "The term [1] is 3 days, i.e. until Friday [2].",
        ),
        # «и т.д.» and «etc.» both split the sentence at the same place.
        (
            "Столы [1], стулья и т.д. [2].",
            "Tables [1], chairs, etc. [2].",
        ),
        # A decimal point is not a sentence terminator in either language.
        (
            "Ставка 3.5% [1], штраф 3.7% [2].",
            "The rate is 3.5% [1], the penalty 3.7% [2].",
        ),
        # Initials keep the same split pattern across the translation.
        (
            "А. С. Пушкин [1] и В. Г. Белинский [2].",
            "A. S. Pushkin [1] and V. G. Belinsky [2].",
        ),
        # «U.S.» is split by the same rule on both sides — still one marker per part.
        (
            "Офис в U.S. [1], склад в U.S. [2].",
            "The office in the U.S. [1], the warehouse in the U.S. [2].",
        ),
        # «e.g.» splits both bodies the same way.
        (
            "Товары, e.g. стулья [1], столы [2].",
            "Goods, e.g. chairs [1], tables [2].",
        ),
    ),
)
@pytest.mark.asyncio()
async def test_a_faithful_translation_keeping_the_abbreviation_pattern_is_accepted(
    russian_text: str,
    translated: str,
) -> None:
    returned = await run_repair(russian(ParagraphBlock(text=russian_text)), translated)

    assert returned.blocks[0].text == translated  # type: ignore[union-attr]
    assert "[1]" in returned.blocks[0].text  # type: ignore[union-attr]


@pytest.mark.asyncio()
async def test_expanding_a_russian_abbreviation_is_accepted_by_the_sentence_check() -> None:
    """«т.к.» is an abbreviation, not a sentence end: expanding it does not move a marker.

    Source «Оплата позже [1], т.к. договор подписан [2].» used to be cut after «т.» into
    two marker sentences, so C compared ``{(1,), (2,)}`` with the rewrite's ``{(1, 2)}``
    and kept the untranslated document. The splitter now keeps the abbreviation dot inside
    its sentence (``repair._terminator_is_boundary``), so both corpora carry one group.
    """
    returned = await run_repair(
        russian(ParagraphBlock(text="Оплата позже [1], т.к. договор подписан [2].")),
        "Payment is later [1], because the contract is signed [2].",
    )

    assert returned.blocks[0].text == "Payment is later [1], because the contract is signed [2]."  # type: ignore[union-attr]


@pytest.mark.asyncio()
async def test_introducing_an_english_abbreviation_is_accepted_by_the_sentence_check() -> None:
    """The other direction: «e.g.» between two markers no longer splits them apart.

    An abbreviation *before* the first marker was always harmless (the split added a
    marker-free sentence); the false refusal was the case where the split landed between
    ``[1]`` and ``[2]`` and made C see two groups where the source had one.
    """
    returned = await run_repair(
        russian(ParagraphBlock(text="Товары [1], например стулья [2], в наличии.")),
        "Goods [1], e.g. chairs [2], are available.",
    )

    assert returned.blocks[0].text == "Goods [1], e.g. chairs [2], are available."  # type: ignore[union-attr]


@pytest.mark.asyncio()
async def test_expanding_initials_is_accepted_by_the_sentence_check() -> None:
    """A dot after a one-letter token is an initial, so the source keeps one group."""
    returned = await run_repair(
        russian(ParagraphBlock(text="А. С. Пушкин [1] и В. Г. Белинский [2].")),
        "Alexander Pushkin [1] and Vissarion Belinsky [2].",
    )

    assert returned.blocks[0].text == "Alexander Pushkin [1] and Vissarion Belinsky [2]."  # type: ignore[union-attr]


# --- the refusal reason is a log field, one per fired check ----------------------------


def test_the_rejection_reasons_are_the_documented_closed_five() -> None:
    """Adding a check must extend this tuple, or its refusals become unattributable."""
    from typing import get_args

    # A ``type`` alias is a ``TypeAliasType``; its members live in ``__value__``, and
    # ``get_args`` on the alias itself returns () rather than the literal's parameters.
    assert get_args(repair.LocaleRepairRejectReason.__value__) == (
        "parse_error",
        "marker_set",
        "marker_order",
        "sentence_group",
        "marker_form",
    )


def _rejection_case(reason: str) -> tuple[ContentDocument, str]:
    """(document, rewrite) refused by exactly this suite's check."""
    if reason == "marker_order":
        return (
            two_claims(),
            "Delivery takes 10 days [2].\n\nThe penalty is 0.1% per day of delay [1].",
        )
    if reason == "sentence_group":
        return (
            two_claims(),
            "Delivery takes 10 days [1], the penalty is 0.1% per day [2].",
        )
    if reason == "marker_form":
        return (
            two_claims(),
            "Delivery takes 10 days [ 1 ].\n\nThe penalty is 0.1% per day of delay [2].",
        )
    raise AssertionError(f"reason {reason} belongs to the F1/F2 suite")


@pytest.mark.parametrize("reason", ("marker_order", "sentence_group", "marker_form"))
@pytest.mark.asyncio()
async def test_each_refusal_logs_its_reason_and_counts_failed_kept_document(reason: str) -> None:
    """The reason names the check that fired; the metric stays the closed outcome.

    Each case is refused by a different guard (A, C, form), so a shared helper that
    reported a constant reason — or the last branch reusing the first reason — fails here.
    ``failed_kept_document`` is one series for all three: no per-reason label.
    """
    from structlog.testing import capture_logs

    from palatium_ai.core.observability.metrics import agent_metrics

    document, rewrite = _rejection_case(reason)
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
