# tests/unit/test_skill_hybrid_ranker.py

"""Hybrid skill ranker: pure, deterministic, and invisible while the flag is off.

The flag is the whole contract: with ``SKILLS_HYBRID_RANKER=false`` the turn must rank
exactly as before, so a deployment that never asked for the experiment cannot be moved by
it. These tests pin the ordering, the empty-answer floor and the flag plumbing — the
quality claim itself (recall on the frozen split) lives in ``tests/eval``.
"""

from __future__ import annotations

import pytest

from palatium_ai.application.agents import skill_hydrate
from palatium_ai.application.services.skill_ranking import (
    HYBRID_RANKER,
    LEXICAL_RANKER,
    configure_skill_ranker,
    current_skill_ranker,
    ranker_name,
    skill_ranker,
)
from palatium_ai.core.config.skills import SkillsConfig
from palatium_ai.domain.skills.hybrid import HybridWeights, rank_skill_entries_hybrid
from palatium_ai.domain.skills.select import SkillEntry, select_skills_by_overlap

_ENTRIES = (
    SkillEntry(
        name="meeting-minutes",
        description="Протокол совещания: решения, задачи, сроки, ответственные.",
        shapes=("prose",),
    ),
    SkillEntry(
        name="payments-analysis",
        description="Анализ выручки, CAC, LTV и конверсии по таблице.",
        shapes=("comparison_table",),
    ),
    SkillEntry(
        name="brand-voice",
        description="Тон и голос бренда в текстах.",
        shapes=(),
    ),
)


def test_domain_prior_reaches_a_card_that_shares_no_word_with_the_ask() -> None:
    """«оформи записку по итогам встречи» vs a card worded «протокол совещания»."""
    ask = "оформи записку по итогам встречи с подрядчиком"
    lexical = select_skills_by_overlap(ask, _ENTRIES)
    hybrid = rank_skill_entries_hybrid(ask, _ENTRIES)
    assert lexical == (), "no word is shared — the lexical scorer is right to stay silent"
    assert "meeting-minutes" in {rank.name for rank in hybrid if rank.qualified}


def test_ranking_is_deterministic() -> None:
    ask = "посчитай CAC и LTV по выручке"
    first = rank_skill_entries_hybrid(ask, _ENTRIES)
    second = rank_skill_entries_hybrid(ask, _ENTRIES)
    assert [rank.name for rank in first] == [rank.name for rank in second]
    assert first[0].name == "payments-analysis"


def test_declared_shape_still_wins_the_first_slot() -> None:
    ranked = rank_skill_entries_hybrid("сравни два числа", _ENTRIES, response_shape="comparison_table")
    assert ranked[0].name == "payments-analysis"
    assert ranked[0].qualified is True


def test_require_signal_keeps_the_empty_answer_possible() -> None:
    """The product variant must be able to return nothing for an out-of-domain ask."""
    ask = "привет, как дела"
    product = rank_skill_entries_hybrid(ask, _ENTRIES, weights=HybridWeights(require_signal=True))
    always = rank_skill_entries_hybrid(ask, _ENTRIES, weights=HybridWeights(require_signal=False))
    assert not any(rank.qualified for rank in product)
    assert all(rank.qualified for rank in always), "the benchmark variant fills every slot by design"


def test_scores_follow_the_weights() -> None:
    ask = "протокол встречи"
    lean_lexical = rank_skill_entries_hybrid(ask, _ENTRIES, weights=HybridWeights(lexical=10.0, domain=0.0))
    lean_domain = rank_skill_entries_hybrid(ask, _ENTRIES, weights=HybridWeights(lexical=0.0, domain=10.0))
    assert lean_lexical[0].name == "meeting-minutes"
    assert lean_domain[0].name == "meeting-minutes"
    assert lean_lexical[0].score != lean_domain[0].score


def test_default_ranker_is_the_shipping_one() -> None:
    assert current_skill_ranker() == LEXICAL_RANKER
    assert ranker_name(False) == LEXICAL_RANKER
    assert ranker_name(True) == HYBRID_RANKER


def test_scoped_binding_restores_the_previous_ranker() -> None:
    with skill_ranker(HYBRID_RANKER):
        assert current_skill_ranker() == HYBRID_RANKER
    assert current_skill_ranker() == LEXICAL_RANKER


def test_unknown_ranker_is_a_programming_error() -> None:
    with pytest.raises(ValueError, match="unknown skill ranker"), skill_ranker("magic"):
        pass


def test_flag_is_off_by_default() -> None:
    assert SkillsConfig().hybrid_ranker is False


def test_flag_reads_the_env_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SKILLS_HYBRID_RANKER", "true")
    assert SkillsConfig().hybrid_ranker is True


def test_configure_sets_the_process_default_and_can_be_reset() -> None:
    try:
        configure_skill_ranker(HYBRID_RANKER)
        assert current_skill_ranker() == HYBRID_RANKER
    finally:
        configure_skill_ranker(LEXICAL_RANKER)
    assert current_skill_ranker() == LEXICAL_RANKER


def test_hydration_calls_the_hybrid_ranker_only_when_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    real = skill_hydrate.rank_skill_entries_hybrid

    def _spy(*args, **kwargs):
        calls.append("hybrid")
        return real(*args, **kwargs)

    monkeypatch.setattr(skill_hydrate, "rank_skill_entries_hybrid", _spy)
    ask = "сделай протокол по встрече"

    skill_hydrate._select_names(ask, _ENTRIES, response_shape=None)
    assert calls == [], "the shipping flag must not reach the experimental scorer"

    with skill_ranker(HYBRID_RANKER):
        names = skill_hydrate._select_names(ask, _ENTRIES, response_shape=None)
    assert calls == ["hybrid"]
    assert names
    assert names[0] == "meeting-minutes"
