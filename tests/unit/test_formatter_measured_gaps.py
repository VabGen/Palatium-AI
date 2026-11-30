"""Deterministic draft: measured gaps must reach the user even without catalog copy (I7).

The schema-failure fallback ends in a deterministic document, and ``worker_missing`` is
the only lawful source of the gap list. Before this test the callout was dropped when the
locale had no ``grounded_missing_line`` — a partial answer looked complete (the silent gap
I7 forbids). The fallback now ships the measured codes in a neutral warning callout (data,
not catalog prose) and counts ``palatium_formatter_gap_line_missing_total{locale}`` so the
catalog PR can fill the key locale by locale. English fallback stays removed (F4).
"""

from __future__ import annotations

import pytest

from palatium_ai.application.agents.formatter.agent import _with_measured_gaps
from palatium_ai.application.i18n import DECLARED_LOCALES
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import ContentDocument, DocumentMeta, ParagraphBlock
from palatium_ai.domain.mcp.models import ToolExecutionPlan


def _task(*, locale: str, missing: tuple[str, ...] = ()) -> FormatterInput:
    return FormatterInput(
        task_id="t-measured-gaps",
        context_packet=ContextPacket(
            task_id="t-measured-gaps",
            user_text="проверь договор",
            task_kind="knowledge_request",
            route="researcher",
            route_plan="answer",
            requires_mcp=False,
            execution_plan=ToolExecutionPlan(
                strategy="reason_only",
                requires_tool_call=False,
                rationale="r",
            ),
            context_summary="s",
        ),
        worker_summary="черновик",
        response_locale=locale,
        worker_missing=missing,
    )


def _draft() -> ContentDocument:
    return ContentDocument(
        schema_version=1,
        locale="und",
        title=None,
        blocks=(ParagraphBlock(text="Измеренный черновик."),),
        actions=(),
        meta=DocumentMeta(confidence=0.5),
    )


def _callouts(document: ContentDocument) -> list[object]:
    return [block for block in document.blocks if block.type == "callout"]


def test_a_reviewed_locale_names_the_gaps_with_catalog_copy() -> None:
    """``ru`` has the reviewed keys: the callout carries the partial title and the line."""
    task = _task(locale="ru-RU", missing=("pages_3_4_unread",))

    document = _with_measured_gaps(_draft(), task_input=task)

    callouts = _callouts(document)
    assert len(callouts) == 1
    assert callouts[0].title == "Ответ неполный: проверено частично"
    assert "pages_3_4_unread" in callouts[0].body
    assert document.meta.requires_review is True


def test_a_locale_without_gap_copy_still_ships_the_measured_codes() -> None:
    """``de`` has no ``grounded_missing_line``: the gaps are data, so they are not dropped."""
    task = _task(locale="de-DE", missing=("pages_3_4_unread", "table_2_unreadable"))
    before = agent_metrics.gap_line_missing_count("de")

    document = _with_measured_gaps(_draft(), task_input=task)

    callouts = _callouts(document)
    assert len(callouts) == 1
    assert callouts[0].title is None, "no English title, and the key is not reviewed"
    assert callouts[0].icon == "warning"
    assert callouts[0].tone == "warning"
    assert callouts[0].body == "pages_3_4_unread; table_2_unreadable"
    assert agent_metrics.gap_line_missing_count("de") == before + 1


def test_an_unshipped_locale_folds_into_other() -> None:
    """040 cardinality: a user-supplied tag must not become a new series."""
    task = _task(locale="xx-YY", missing=("pages_3_4_unread",))
    before = agent_metrics.gap_line_missing_count("other")

    document = _with_measured_gaps(_draft(), task_input=task)

    assert len(_callouts(document)) == 1
    assert agent_metrics.gap_line_missing_count("other") == before + 1


def test_no_measured_gaps_adds_no_callout() -> None:
    """With nothing measured as missing, a callout would be an invented accusation (I7)."""
    document = _with_measured_gaps(_draft(), task_input=_task(locale="de-DE"))

    assert _callouts(document) == []
    assert document.meta.requires_review is True


@pytest.mark.parametrize("locale", ("uk-UA", "be-BY", "fr-FR", "es-ES", "zh-CN", "ar-SA", "he-IL"))
def test_every_zero_key_locale_gets_the_neutral_marker(locale: str) -> None:
    """The eight catalogues without trust copy must all hit the same fallback, not silence."""
    document = _with_measured_gaps(_draft(), task_input=_task(locale=locale, missing=("pages_3_4_unread",)))

    callouts = _callouts(document)
    assert len(callouts) == 1
    assert callouts[0].body == "pages_3_4_unread"


# --- 040: the label sets are closed ---------------------------------------------------


@pytest.mark.parametrize(
    "junk",
    ("zz-ZZ", "ru;drop", "und", "../../etc/passwd", "12345", "x" * 200),
)
def test_an_unmappable_locale_never_becomes_a_series(junk: str) -> None:
    """``locale`` is the only open label, so it folds into ``other`` before Prometheus sees it.

    Without the fold a user-supplied tag would create one series per request — an unbounded
    label set, which is the one thing 040 forbids outright. This pins the fold itself (the
    metric is the single place that decides); end-to-end coverage of the marker branch is
    ``test_every_zero_key_locale_gets_the_neutral_marker`` and the ``zz-ZZ`` case below.
    """
    before_other = agent_metrics.gap_line_missing_count("other")

    agent_metrics.record_gap_line_missing(locale=junk)

    assert agent_metrics.gap_line_missing_count("other") == before_other + 1
    assert agent_metrics.gap_line_missing_count(junk) == 0, "the raw tag must never be a series"


def test_a_private_subtag_keeps_its_declared_language_not_the_raw_tag() -> None:
    """``ru-RU-x-private`` is still ``ru``: the fold keeps the language, drops the tag."""
    before = agent_metrics.gap_line_missing_count("ru")

    agent_metrics.record_gap_line_missing(locale="ru-RU-x-private")

    assert agent_metrics.gap_line_missing_count("ru") == before + 1
    assert agent_metrics.gap_line_missing_count("ru-RU-x-private") == 0


def test_an_underscore_tag_keeps_its_language() -> None:
    """``ru_RU`` is a tag too: Java/HTTP clients send ``_`` and it used to fold into ``other``."""
    before = agent_metrics.gap_line_missing_count("ru")
    before_other = agent_metrics.gap_line_missing_count("other")

    agent_metrics.record_gap_line_missing(locale="ru_RU")

    assert agent_metrics.gap_line_missing_count("ru") == before + 1
    assert agent_metrics.gap_line_missing_count("ru_RU") == 0
    assert agent_metrics.gap_line_missing_count("other") == before_other


@pytest.mark.parametrize("junk", ("zz-ZZ", "ru;drop", "und", "../../etc/passwd", "12345", "x" * 200))
def test_both_locale_counters_fold_the_same_tag_the_same_way(junk: str) -> None:
    """One normaliser, two counters: a tag cannot be ``ru`` in one series and ``other`` in another.

    ``record_trust_notice`` and ``record_gap_line_missing`` both take a user-supplied tag,
    so they must agree on the closed label set. Before the shared normaliser only the gap
    counter understood ``_``, and junk tags were folded by two copies of the same rule.
    """
    gap_before = {label: agent_metrics.gap_line_missing_count(label) for label in ("other", "ru")}
    trust_before = agent_metrics.trust_notice_count("provenance", "rendered", "other")

    agent_metrics.record_gap_line_missing(locale=junk)
    agent_metrics.record_trust_notice(kind="provenance", outcome="rendered", locale=junk)

    assert agent_metrics.gap_line_missing_count("other") == gap_before["other"] + 1
    assert agent_metrics.gap_line_missing_count("ru") == gap_before["ru"]
    assert agent_metrics.trust_notice_count("provenance", "rendered", "other") == trust_before + 1
    for _kind, _outcome, locale in agent_metrics.trust_notice_labels():
        assert locale in set(DECLARED_LOCALES) | {"other"}


def test_a_fully_unknown_tag_reaches_the_marker_and_folds() -> None:
    """``zz-ZZ`` is a valid shape but no shipped language: prose does not rescue it."""
    before = agent_metrics.gap_line_missing_count("other")

    document = _with_measured_gaps(_draft(), task_input=_task(locale="zz-ZZ", missing=("pages_3_4_unread",)))

    assert len(_callouts(document)) == 1
    assert agent_metrics.gap_line_missing_count("other") == before + 1


def test_every_locale_label_is_a_declared_language_or_other() -> None:
    """The literal set the counter can emit: the 11 shipped languages plus ``other``."""
    from palatium_ai.application.i18n import DECLARED_LOCALES

    emitted = set(agent_metrics.gap_line_missing_labels())

    assert emitted <= set(DECLARED_LOCALES) | {"other"}
    assert "other" in emitted, "the fold must be exercised by this module's tests"
    assert "de" in emitted, "a shipped language keeps its own series, not ``other``"


@pytest.mark.parametrize("locale", ("de-DE", "kk-KZ"))
def test_the_neutral_marker_is_catalog_independent(locale: str) -> None:
    """Point 4: the marker is an icon + the measured codes — never a ``grounded_*`` key.

    ``de`` has no trust copy and ``kk`` has ``grounded_summary_body`` but not
    ``grounded_missing_line``; both must produce the identical body — the measured codes
    joined verbatim — so the marker cannot silently become catalog-dependent.
    """
    task = _task(locale=locale, missing=("pages_3_4_unread", "table_2_unreadable"))

    document = _with_measured_gaps(_draft(), task_input=task)

    callouts = _callouts(document)
    assert len(callouts) == 1
    assert callouts[0].icon == "warning"
    assert callouts[0].tone == "warning"
    assert callouts[0].title is None
    assert callouts[0].body == "pages_3_4_unread; table_2_unreadable"
