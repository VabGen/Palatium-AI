"""D2: rewrite несёт каждое требование пользовательского запроса (055).

Улика 21.11 (`nodes.py:430`): `raw_chars=14 → rewritten_chars=428` (30×), 43→299,
47→269, 61→156, 55→183, и warning `contextualizer.rewrite_dropped_user_ask` при этом
продолжал идти. Механизм дефекта виден в каноне `rewrite_preserves_ask`: он проверяет,
что rewrite «касается того же запроса» (выжил хотя бы один содержательный токен), но не
проверяет, что **каждое** требование запроса в rewrite осталось. Запрос «покажи отчёт и
дай рекомендации», переписанный в «покажи отчёт по индексам», проходит гейт: «отчёт»
выжил, «рекомендации» тихо потеряны — ход отвечает на половину вопроса.

D2 вводит проверку покрытия по **единицам требования** (структурно: терминаторы
предложения + сочинительные союзы, без списков фраз) и структурный дифф для лога.
Потеря единицы — не стилистика: эффективный запрос хода пересобирается из слов
пользователя, а Contextualizer помечается `partial` с видимой причиной. Раздувание
запроса на self-contained (`new_topic`) ходу — тоже дефект: такая реплика по контракту
завершена без истории, поэтому добавленная rewrite-масса — требования, которых
пользователь не высказывал.
"""

from __future__ import annotations

from palatium_ai.domain.policies.continuity import ContinuityPolicy
from palatium_ai.domain.policies.rewrite_coverage import (
    RewriteCoverage,
    RewriteCoveragePolicy,
    rewrite_ballooned,
)

_STACKED = "покажи отчёт и дай рекомендации"
_PARTIAL_REWRITE = "Покажи отчёт по индексам PostgreSQL за квартал."
_COMPLETE_REWRITE = "Покажи отчёт за квартал и дай рекомендации по индексам."
_SELF_CONTAINED = "сравни условия аренды офиса в Минске и Бресте для компании"
_INVENTED_CONSTRAINTS = (
    "Сравни условия аренды офиса в Минске и Бресте для компании за 2026 год, с учётом ставок, коммунальных платежей и индексации."
)


def test_requirement_units_split_stacked_asks() -> None:
    units = RewriteCoveragePolicy.requirement_units(_STACKED)
    assert len(units) == 2
    assert "отчёт" in units[0]
    assert "рекомендации" in units[1]


def test_a_dropped_requirement_is_detected() -> None:
    coverage = RewriteCoveragePolicy.inspect(user_text=_STACKED, rewritten=_PARTIAL_REWRITE)
    assert coverage.requirement_dropped is True
    assert coverage.dropped_all is False
    assert len(coverage.lost_units) == 1
    assert "рекомендации" in coverage.lost_units[0]


def test_a_complete_rewrite_is_not_flagged() -> None:
    coverage = RewriteCoveragePolicy.inspect(user_text=_STACKED, rewritten=_COMPLETE_REWRITE)
    assert coverage.requirement_dropped is False
    assert coverage.lost_units == ()


def test_enrichment_of_a_single_anaphoric_ask_is_not_flagged() -> None:
    """Регресс канона: «дай короткую сводку» → «Сводка причин роста цен» — не потеря."""
    coverage = RewriteCoveragePolicy.inspect(
        user_text="дай короткую сводку",
        rewritten="Сводка причин роста цен на иван-чай",
    )
    assert coverage.requirement_dropped is False


def test_rebuild_returns_the_users_own_complete_ask() -> None:
    rebuilt = RewriteCoveragePolicy.rebuild(user_text=_STACKED, rewritten=_PARTIAL_REWRITE)
    assert rebuilt == _STACKED, "пересборка — слова пользователя, а не парафраз модели"


def test_a_faithful_rewrite_is_the_effective_ask() -> None:
    rebuilt = RewriteCoveragePolicy.rebuild(user_text=_STACKED, rewritten=_COMPLETE_REWRITE)
    assert rebuilt == _COMPLETE_REWRITE


def test_the_diff_counts_are_structural_and_carry_no_text() -> None:
    """Лог получает дифф числами: текст реплик в логах запрещён (I4/020)."""
    coverage = RewriteCoveragePolicy.inspect(user_text=_STACKED, rewritten=_PARTIAL_REWRITE)
    counts = coverage.counts()
    assert set(counts) == {
        "raw_chars",
        "rewritten_chars",
        "added_chars",
        "content_added",
        "content_dropped",
        "requirement_units",
        "requirements_lost",
        "requirement_dropped",
        "ballooned",
    }
    for value in counts.values():
        assert isinstance(value, (int, bool)), "в дифф попадают только числа и флаги"
    assert counts["content_dropped"] == 1
    assert counts["added_chars"] == len(_PARTIAL_REWRITE) - len(_STACKED)
    assert counts["requirement_dropped"] is True


def test_ballooning_uses_the_canon_threshold() -> None:
    assert rewrite_ballooned(14, 428) is True
    assert rewrite_ballooned(64, 100) is False


def test_a_lost_requirement_pins_the_effective_ask_to_the_raw_turn() -> None:
    effective = ContinuityPolicy.resolve_effective_user_text(
        raw_user_text=_STACKED,
        rewritten_query=_PARTIAL_REWRITE,
        has_turn_attachments=False,
    )
    assert effective == _STACKED
    assert "рекомендации" in effective


def test_a_ballooned_self_contained_rewrite_is_not_the_effective_ask() -> None:
    """new_topic по контракту завершён без истории: добавленная масса — не запрос."""
    coverage = RewriteCoveragePolicy.inspect(user_text=_SELF_CONTAINED, rewritten=_INVENTED_CONSTRAINTS)
    assert coverage.requirement_dropped is False, "требования сохранены; дефект — раздувание"
    assert coverage.ballooned is True

    effective = ContinuityPolicy.resolve_effective_user_text(
        raw_user_text=_SELF_CONTAINED,
        rewritten_query=_INVENTED_CONSTRAINTS,
        has_turn_attachments=False,
        continuation_kind="new_topic",
    )
    assert effective == _SELF_CONTAINED


def test_a_prior_bound_enrichment_is_kept_whole() -> None:
    """Для answer/format rewrite законно называет референт — его не срезаем."""
    enriched = "Сводка причин роста цен на иван-чай"
    effective = ContinuityPolicy.resolve_effective_user_text(
        raw_user_text="дай короткую сводку",
        rewritten_query=enriched,
        has_turn_attachments=False,
        continuation_kind="answer",
    )
    assert effective == enriched


def test_coverage_is_a_closed_contract() -> None:
    coverage = RewriteCoverage(
        units=(),
        lost_units=(),
        raw_chars=0,
        rewritten_chars=0,
        added_chars=0,
        content_added=0,
        content_dropped=0,
        ballooned=False,
    )
    assert coverage.requirement_dropped is False
    assert coverage.dropped_all is False
