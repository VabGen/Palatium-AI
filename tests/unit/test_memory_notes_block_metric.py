# tests/unit/test_memory_notes_block_metric.py

"""D4b-3: у счётчика канала ``RECENT NOTES`` закрытый набор исходов, а не свободный ярлык.

Зачем тест на метрику. Счётчик читают в дашборде отношением ``dropped / (delivered +
dropped)``, поэтому второй, «похожий» ярлык (опечатка в вызывающем, ``Dropped``,
``delivered_v2``) навсегда испортил бы знаменатель: Prometheus не склеивает ярлыки, а
никто не заметит, что половина ходов не попала в сумму. Граница и есть предмет теста:
всё, что не входит в закрытый набор, падает в ``unknown`` — кардинальность ограничена,
а неверный вызов виден отдельной серией.
"""

from __future__ import annotations

from palatium_ai.core.observability.metrics import agent_metrics


def test_the_four_shipped_outcomes_are_counted_apart() -> None:
    names = ("delivered", "delivered_partial", "dropped_marker", "dropped_blank")
    before = {name: agent_metrics.memory_notes_block_count(name) for name in names}

    for name in names:
        agent_metrics.record_memory_notes_block(outcome=name)

    for name in names:
        assert agent_metrics.memory_notes_block_count(name) == before[name] + 1


def test_an_unknown_outcome_lands_in_its_own_bucket() -> None:
    """Опечатка не должна увеличивать ни один настоящий исход (иначе знаменатель врёт)."""
    names = ("delivered", "delivered_partial", "dropped_marker", "dropped_blank")
    before = {name: agent_metrics.memory_notes_block_count(name) for name in names}
    unknown = agent_metrics.memory_notes_block_count("unknown")

    agent_metrics.record_memory_notes_block(outcome="Dropped")

    assert agent_metrics.memory_notes_block_count("unknown") == unknown + 1
    for name in names:
        assert agent_metrics.memory_notes_block_count(name) == before[name]


def test_the_retired_single_drop_label_does_not_fold_into_a_real_outcome() -> None:
    """``dropped`` без причины больше не настоящий исход: он не различал потерю и пробел."""
    unknown = agent_metrics.memory_notes_block_count("unknown")
    dropped_marker = agent_metrics.memory_notes_block_count("dropped_marker")

    agent_metrics.record_memory_notes_block(outcome="dropped")

    assert agent_metrics.memory_notes_block_count("unknown") == unknown + 1
    assert agent_metrics.memory_notes_block_count("dropped_marker") == dropped_marker
