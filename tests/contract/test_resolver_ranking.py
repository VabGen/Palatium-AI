# tests/contract/test_resolver_ranking.py

"""Ranking of thread-file candidates (SPEC-002 §12 п.3).

The fence this file defends: **ranking never decides identity**. ``ResolverConfig`` only
orders the names an ``ambiguous`` outcome carries (card order) and produces the
``score_top`` / ``score_margin`` diagnostics. Every matrix row therefore asserts the same
status/reason/attachment id with and without the config — if a weight ever started to
promote a file, that assertion is the one that goes red first (055).

The matrix is exhaustive over the axes that matter for a choice card: 0/1/2/3 files ×
mention kind × active document. It is a contract test, not golden: it asserts rules, not
exact prose, so a caption or framing change does not move it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from itertools import product
from uuid import UUID, uuid4

import pytest

from pydantic import ValidationError

from palatium_ai.application.orchestration.policy import resolver_config
from palatium_ai.domain.policies.file_reference import (
    CandidateScore,
    FileRefCandidate,
    FileReferencePolicy,
    ResolverConfig,
    ResolverWeights,
    ranking_summary,
    score_candidates,
)

_NOW = datetime(2026, 11, 19, 12, 0, tzinfo=UTC)
#: Newest first, like ``list_for_thread`` returns them.
_NAMES = ("Обращение.docx", "заявка_сведения_СЭД.docx", "СФОТ_Банки.pdf")

#: Asks that exercise every structural branch: nothing named, a bare pointer, a partial
#: title, an exact name, two names, and an unrelated knowledge question.
_MENTIONS = (
    "",
    "перечитай этот файл",
    "сделай полный разбор файла заявка",
    "Обращение",
    "Обращение и СФОТ_Банки",
    "сколько стоит лицензия",
)


def _cfg() -> ResolverConfig:
    """The shipped table's ranking, read through the same accessor the service uses."""
    return resolver_config()


def _weights(**overrides: float) -> ResolverWeights:
    base = {
        "name_exact": 1.0,
        "name_token_overlap": 0.6,
        "content_overlap": 0.65,
        "active_document": 0.35,
    }
    return ResolverWeights(**{**base, **overrides})


def _candidates(count: int) -> tuple[FileRefCandidate, ...]:
    """``count`` readable files, newest first (the registry's order)."""
    return tuple(
        FileRefCandidate(
            attachment_id=uuid4(),
            filename=_NAMES[index],
            created_at=_NOW - timedelta(days=index),
        )
        for index in range(count)
    )


def _resolve(
    items: tuple[FileRefCandidate, ...],
    *,
    mention: str,
    active: UUID | None,
    cfg: ResolverConfig | None,
) -> object:
    return FileReferencePolicy.resolve(
        items,
        hint_text=mention,
        active_document_id=active,
        cfg=cfg,
        now=_NOW,
    )


_MATRIX = [
    (count, mention, active_index)
    for count, mention, active_index in product(range(4), _MENTIONS, (None, 0, 2))
    if active_index is None or active_index < count
]


@pytest.mark.parametrize("count, mention, active_index", _MATRIX)
def test_ranking_never_changes_who_wins(count: int, mention: str, active_index: int | None) -> None:
    """Same status, reason and ids with the config on and off (055: identity is structural)."""
    items = _candidates(count)
    active = items[active_index].attachment_id if active_index is not None else None
    unranked = _resolve(items, mention=mention, active=active, cfg=None)
    ranked = _resolve(items, mention=mention, active=active, cfg=_cfg())

    assert ranked.status == unranked.status
    assert ranked.reason == unranked.reason
    assert ranked.attachment_id == unranked.attachment_id
    assert ranked.attachment_ids == unranked.attachment_ids
    # Only the order of the listed names may move.
    assert sorted(ranked.candidates) == sorted(unranked.candidates)


@pytest.mark.parametrize("count, mention, active_index", _MATRIX)
def test_scores_stay_in_range_and_summarise_an_ambiguous_set(
    count: int,
    mention: str,
    active_index: int | None,
) -> None:
    items = _candidates(count)
    active = items[active_index].attachment_id if active_index is not None else None
    cfg = _cfg()

    scores = score_candidates(items, cfg=cfg, mention=mention, active_document_id=active, now=_NOW)
    top, margin = ranking_summary(scores)

    assert len(scores) == count
    assert all(0.0 <= item.score <= 1.0 for item in scores)
    assert all(
        item.score <= max(item.name_exact, item.name_overlap, item.content_overlap, item.active_document) for item in scores
    )
    if count == 0:
        assert (top, margin) == (0.0, None)
    elif count == 1:
        # One candidate has no margin: reporting 0.0 would read as a tie in every chart.
        assert top == round(scores[0].score, 6)
        assert margin is None
    else:
        assert top == round(scores[0].score, 6)
        assert margin == pytest.approx(round(scores[0].score - scores[1].score, 6))


def test_active_document_moves_first_but_cannot_clear_the_threshold() -> None:
    """Convenience ordering for the card — not evidence that the ask named the file."""
    items = _candidates(3)
    active = items[2].attachment_id
    cfg = _cfg()

    resolution = _resolve(items, mention="сколько стоит лицензия", active=active, cfg=cfg)
    scores = score_candidates(
        items,
        cfg=cfg,
        mention="сколько стоит лицензия",
        active_document_id=active,
        now=_NOW,
    )

    assert resolution.status == "ambiguous"
    assert resolution.reason == "several_thread_files"
    assert resolution.candidates[0] == _NAMES[2]
    assert scores[0].active_document == cfg.weights.active_document
    assert scores[0].score < cfg.match_threshold, "the active document alone is never 'decided'"


def test_exact_name_outranks_the_active_document_of_the_dialog() -> None:
    items = _candidates(3)
    active = items[2].attachment_id

    resolution = _resolve(items, mention="Обращение", active=active, cfg=_cfg())
    scores = score_candidates(items, cfg=_cfg(), mention="Обращение", active_document_id=active, now=_NOW)

    assert resolution.status == "resolved"
    assert resolution.attachment_id == items[0].attachment_id
    assert resolution.reason == "name_in_turn_text"
    assert scores[0].filename == _NAMES[0]
    assert scores[0].name_exact == _cfg().weights.name_exact
    assert scores[0].score > scores[1].score


def test_two_named_files_are_reported_as_a_near_tie_over_exactly_that_subset() -> None:
    items = _candidates(3)

    resolution = _resolve(items, mention="Обращение и СФОТ_Банки", active=None, cfg=_cfg())
    scores = score_candidates(items, cfg=_cfg(), mention="Обращение и СФОТ_Банки", now=_NOW)
    _top, margin = ranking_summary(scores)

    assert resolution.status == "ambiguous"
    assert resolution.reason == "several_names_in_turn_text"
    assert resolution.candidates == (_NAMES[0], _NAMES[2]), "the card lists the named subset, not every upload"
    assert margin is not None
    assert margin < _cfg().ambiguity_margin


def test_a_named_partial_title_keeps_the_structural_reason() -> None:
    """«заявка» resolves by the existing name rule; ranking does not take over that decision."""
    items = _candidates(3)

    unranked = _resolve(items, mention="сделай полный разбор файла заявка", active=None, cfg=None)
    ranked = _resolve(items, mention="сделай полный разбор файла заявка", active=None, cfg=_cfg())

    assert unranked.status == "resolved"
    assert ranked.reason == unranked.reason == "name_in_turn_text"
    assert ranked.attachment_id == unranked.attachment_id == items[1].attachment_id


def test_recency_breaks_a_tie_without_entering_the_score() -> None:
    """Equal evidence → newer row first; ``recency`` stays out of ``score`` (055)."""
    items = tuple(
        FileRefCandidate(
            attachment_id=uuid4(),
            filename=name,
            created_at=_NOW - timedelta(days=index * 3),
        )
        for index, name in enumerate(("Обращение.docx", "СФОТ_Банки.pdf"))
    )

    scores = score_candidates(items, cfg=_cfg(), mention="Обращение и СФОТ_Банки", now=_NOW)

    assert [item.filename for item in scores] == ["Обращение.docx", "СФОТ_Банки.pdf"]
    assert scores[0].score == scores[1].score == _cfg().weights.name_exact
    assert scores[0].recency > scores[1].recency


def test_ranking_is_deterministic_across_calls() -> None:
    items = _candidates(3)
    first = score_candidates(items, cfg=_cfg(), mention="перечитай этот файл", now=_NOW)
    second = score_candidates(items, cfg=_cfg(), mention="перечитай этот файл", now=_NOW)

    assert first == second
    assert all(isinstance(item, CandidateScore) for item in first)


def test_equal_evidence_and_equal_recency_keep_the_registry_order() -> None:
    """SPEC-002 §12 п.3: the last tie-break is registry position, not the alphabet.

    ``list_for_thread`` returns the thread's files newest first, so the registry order is
    the order the user uploaded them. Re-alphabetising a tie shows a card whose numbering
    has nothing to do with the dialog — and the same set can reshuffle between locales,
    because ``casefold`` has no total order across scripts.
    """
    items = tuple(
        FileRefCandidate(attachment_id=uuid4(), filename=name, created_at=_NOW)
        for name in ("яблоко.docx", "Арбуз.docx", "банан.docx")
    )

    scores = score_candidates(items, cfg=_cfg(), mention="", now=_NOW)
    resolution = _resolve(items, mention="перечитай этот файл", active=None, cfg=_cfg())

    assert [item.filename for item in scores] == ["яблоко.docx", "Арбуз.docx", "банан.docx"]
    assert resolution.status == "ambiguous"  # type: ignore[attr-defined]
    assert resolution.candidates == ("яблоко.docx", "Арбуз.docx", "банан.docx")  # type: ignore[attr-defined]


def test_config_refuses_an_active_document_weight_that_could_decide() -> None:
    with pytest.raises(ValidationError, match="active_document must stay below match_threshold"):
        ResolverConfig(
            weights=_weights(active_document=0.55),
            match_threshold=0.55,
            ambiguity_margin=0.15,
            recency_decay_days=7,
        )


def test_config_refuses_a_threshold_an_exact_name_could_not_clear() -> None:
    with pytest.raises(ValidationError, match="match_threshold cannot exceed"):
        ResolverConfig(
            weights=_weights(name_exact=0.5),
            match_threshold=0.55,
            ambiguity_margin=0.15,
            recency_decay_days=7,
        )


def test_config_refuses_a_margin_wider_than_the_name_evidence_gap() -> None:
    with pytest.raises(ValidationError, match="ambiguity_margin cannot exceed"):
        ResolverConfig(
            weights=_weights(),
            match_threshold=0.55,
            ambiguity_margin=0.5,
            recency_decay_days=7,
        )


def test_config_refuses_content_overlap_outranking_an_exact_name() -> None:
    with pytest.raises(ValidationError, match="content_overlap cannot exceed"):
        ResolverConfig(
            weights=_weights(name_exact=0.9, content_overlap=1.0),
            match_threshold=0.55,
            ambiguity_margin=0.15,
            recency_decay_days=7,
        )


def test_search_text_content_overlap_ranks_without_deciding_identity() -> None:
    """Sprint E: lexical OCR overlap lifts score_top; status stays structural."""
    items = (
        FileRefCandidate(
            attachment_id=uuid4(),
            filename="ht_1-5.webp",
            search_text="Иван-чай: оптовые цены выросли за квартал",
            created_at=_NOW,
        ),
        FileRefCandidate(
            attachment_id=uuid4(),
            filename="скан_2.png",
            search_text="Заявление об увеличении исковых требований",
            created_at=_NOW - timedelta(days=1),
        ),
    )
    mention = "дай информацию из текста файла про иван-чай"
    cfg = _cfg()

    resolution = _resolve(items, mention=mention, active=None, cfg=cfg)
    scores = score_candidates(items, cfg=cfg, mention=mention, now=_NOW)
    top, _margin = ranking_summary(scores)

    assert resolution.status == "resolved"
    assert resolution.reason == "content_in_turn_text"
    assert scores[0].filename == "ht_1-5.webp"
    assert scores[0].content_overlap > 0.0
    assert top == scores[0].content_overlap
    assert scores[0].score == scores[0].content_overlap


def test_shipped_table_carries_the_documented_ranking() -> None:
    """The numbers live in ``policy.yaml`` and are pinned here so a silent retune is visible."""
    cfg = resolver_config()

    assert cfg.weights.name_exact == 1.0
    assert cfg.weights.name_token_overlap == 0.6
    assert cfg.weights.content_overlap == 0.65
    assert cfg.weights.active_document == 0.35
    assert cfg.match_threshold == 0.55
    assert cfg.ambiguity_margin == 0.15
    assert cfg.recency_decay_days == 7
