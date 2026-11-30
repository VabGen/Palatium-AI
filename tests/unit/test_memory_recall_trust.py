# tests/unit/test_memory_recall_trust.py

"""Recall carries provenance, and only provenance that may rewrite the user's ask (ADR 0008).

Before this wave a hit was a text with a score. ``hint_texts`` therefore fed the
Contextualizer everything recall found, and an ``inferred`` fact (a guess of extract) could
fill a slot of the rewritten query — the guess then arrived downstream as the user's own
request. Here the bundle keeps ``trust`` per hit and exposes two views:

* ``hint_texts`` — everything (formatter/researcher blocks, unchanged);
* ``rewrite_hint_texts`` — thread pins (the user's own words) plus ``verified`` facts only.
"""

from __future__ import annotations

import pytest

from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.memory.recall import MemoryHit, MemoryRecallBundle

_PIN = "сравни эти два файла"
_VERIFIED = "Обращайся ко мне по имени Алексей"
_INFERRED = "Возможно, работает в Ромашке"
_GRAPH = "Аренда офиса в Минске обсуждалась в марте"
_QUARANTINED = "Подозрительный ввод про пароли"


def _bundle(*hits: MemoryHit) -> MemoryRecallBundle:
    return MemoryRecallBundle(thread_id="th-trust", hits=hits, max_items=8, max_chars=4000)


def _full_bundle() -> MemoryRecallBundle:
    return _bundle(
        MemoryHit(text=_PIN, kind="instruction", score=10_000, source="scratchpad"),
        MemoryHit(text=_VERIFIED, kind="preference", score=900, trust="verified"),
        MemoryHit(text=_INFERRED, kind="fact", score=800, trust="inferred"),
        MemoryHit(text=_GRAPH, kind="fact", score=700, source="graph"),
        MemoryHit(text=_QUARANTINED, kind="fact", score=600, trust="quarantined"),
    )


def test_a_hit_defaults_to_the_lowest_trust() -> None:
    """Fail-closed: an unknown origin must not be able to overwrite the ask."""
    assert MemoryHit(text="что-то").trust == "inferred"


def test_hint_records_carry_trust_and_source() -> None:
    records = _full_bundle().hint_records()

    assert [record.trust for record in records] == ["inferred", "verified", "inferred", "inferred", "quarantined"]
    assert [record.source for record in records] == ["scratchpad", "medium", "medium", "graph", "medium"]


def test_hint_texts_stays_complete_for_non_rewrite_consumers() -> None:
    """The formatter/researcher blocks must not lose an inferred hint: only rewrite narrows."""
    assert _full_bundle().hint_texts == (_PIN, _VERIFIED, _INFERRED, _GRAPH, _QUARANTINED)


def test_rewrite_keeps_thread_pins_and_verified_facts_only() -> None:
    assert _full_bundle().rewrite_hint_texts == (_PIN, _VERIFIED)


def test_a_scratchpad_pin_qualifies_by_source_even_without_a_stamp() -> None:
    """A pin is the user's own words in this thread — the anaphora referent — not a guess."""
    bundle = _bundle(MemoryHit(text=_PIN, kind="instruction", score=1, source="scratchpad"))

    assert bundle.rewrite_hint_texts == (_PIN,)


def test_inferred_and_quarantined_facts_never_rewrite_the_ask() -> None:
    bundle = _bundle(
        MemoryHit(text=_INFERRED, kind="fact", score=1, trust="inferred"),
        MemoryHit(text=_QUARANTINED, kind="fact", score=1, trust="quarantined"),
    )

    assert bundle.rewrite_hint_texts == ()


def test_a_graph_fact_without_provenance_drops_out_of_the_rewrite() -> None:
    """Positive control: the *absence* of a label still means ``inferred``.

    Since «провенанс в графе» landed, the adapters stamp ``trust`` on a node, so a graph
    hit can carry ``verified`` (see ``test_a_verified_graph_fact_may_rewrite``). What has
    not changed is the default: a hit constructed without provenance is a hypothesis.
    """
    bundle = _bundle(MemoryHit(text=_GRAPH, kind="fact", score=1, source="graph"))

    assert bundle.rewrite_hint_texts == ()
    assert bundle.hint_texts == (_GRAPH,), "it is still a hint for prompts, just not for the rewrite"


def test_a_verified_graph_fact_may_rewrite() -> None:
    """Provenance is what matters, not the source: a confirmed L4 fact is a confirmed fact."""
    bundle = _bundle(MemoryHit(text=_GRAPH, kind="fact", score=1, source="graph", trust="verified"))

    assert bundle.rewrite_hint_texts == (_GRAPH,)
    assert bundle.rewrite_dropped_hint_sources == ()


@pytest.mark.parametrize("max_items,expected", ((1, (_PIN,)), (2, (_PIN, _VERIFIED))))
def test_rewrite_respects_the_same_item_budget(max_items: int, expected: tuple[str, ...]) -> None:
    """Budget is spent once, in ``hint_records``; both views cannot drift on it."""
    bundle = MemoryRecallBundle(
        thread_id="th-trust",
        hits=_full_bundle().hits,
        max_items=max_items,
        max_chars=4000,
    )

    assert bundle.rewrite_hint_texts == expected


def test_dropped_sources_are_the_mirror_of_the_rewrite_view() -> None:
    """The metric input names exactly the hints the rewrite withheld, one per hint."""
    assert _full_bundle().rewrite_dropped_hint_sources == ("medium", "graph", "medium")


def test_dropped_sources_follow_the_same_budget_as_the_rewrite() -> None:
    """A hint outside the item budget was never a candidate, so it is not counted as dropped."""
    bundle = MemoryRecallBundle(
        thread_id="th-trust",
        hits=_full_bundle().hits,
        max_items=1,
        max_chars=4000,
    )

    assert bundle.rewrite_hint_texts == (_PIN,)
    assert bundle.rewrite_dropped_hint_sources == ()


def test_a_graph_fact_is_counted_as_a_dropped_rewrite_hint() -> None:
    """The graph debt is measurable: the fact is present, yet the rewrite never sees it."""
    bundle = _bundle(MemoryHit(text=_GRAPH, kind="fact", score=1, source="graph"))

    assert bundle.rewrite_dropped_hint_sources == ("graph",)


def test_the_dropped_hint_metric_uses_a_closed_source_set() -> None:
    """``MemoryHit.source`` is a bare ``str``; an unknown value folds into ``other``.

    Prometheus never merges two spellings, so an open label would fragment the series
    and make the graph-share ratio incomparable (040).
    """
    before_graph = agent_metrics.memory_rewrite_hints_dropped_count("graph")
    before_other = agent_metrics.memory_rewrite_hints_dropped_count("other")

    agent_metrics.record_memory_rewrite_hint_dropped(source="graph")
    agent_metrics.record_memory_rewrite_hint_dropped(source="caller-supplied-label")

    assert agent_metrics.memory_rewrite_hints_dropped_count("graph") == before_graph + 1
    assert agent_metrics.memory_rewrite_hints_dropped_count("other") == before_other + 1
    assert agent_metrics.memory_rewrite_hints_dropped_count("caller-supplied-label") == before_other + 1


def test_rewrite_budget_can_drop_a_verified_fact_that_does_not_fit() -> None:
    """A verified fact outside the char budget is dropped, not force-fed past the cap."""
    pin = "x" * 90
    bundle = MemoryRecallBundle(
        thread_id="th-trust",
        hits=(
            MemoryHit(text=pin, kind="instruction", score=10_000, source="scratchpad"),
            MemoryHit(text=_VERIFIED, kind="preference", score=900, trust="verified"),
        ),
        max_items=8,
        max_chars=100,
    )

    assert bundle.rewrite_hint_texts == (pin,)
