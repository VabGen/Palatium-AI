"""P4 step 2 — bounded unread-chunk search while requisite fields remain open."""

from __future__ import annotations

from dataclasses import dataclass

from palatium_ai.domain.policies.researcher_observation import ResearcherObservationPolicy
from palatium_ai.domain.policies.value_grounding import ValueGroundingPolicy


@dataclass(frozen=True, slots=True)
class _Chunk:
    index: int
    start: int
    end: int


def test_unread_search_requires_a_factual_ask_with_pending_fields() -> None:
    """No pending fields or a non-factual ask must not spend another LLM hop."""
    assert not ResearcherObservationPolicy.should_unread_field_search(
        factual_ask=True,
        pending_fields=(),
        unread_chunks_remain=True,
        completed_hops=0,
    )
    assert not ResearcherObservationPolicy.should_unread_field_search(
        factual_ask=False,
        pending_fields=("bank",),
        unread_chunks_remain=True,
        completed_hops=0,
    )
    assert not ResearcherObservationPolicy.should_unread_field_search(
        factual_ask=True,
        pending_fields=("bank",),
        unread_chunks_remain=False,
        completed_hops=0,
    )


def test_unread_search_stops_at_the_policy_hop_budget() -> None:
    """The budget is the existing policy ceiling (default 4), not an open ReAct loop."""
    assert ResearcherObservationPolicy.should_unread_field_search(
        factual_ask=True,
        pending_fields=("bank",),
        unread_chunks_remain=True,
        completed_hops=1,
    )
    assert not ResearcherObservationPolicy.should_unread_field_search(
        factual_ask=True,
        pending_fields=("bank",),
        unread_chunks_remain=True,
        completed_hops=4,
    )
    # A caller-supplied policy.yaml value wins over the default.
    assert not ResearcherObservationPolicy.should_unread_field_search(
        factual_ask=True,
        pending_fields=("bank",),
        unread_chunks_remain=True,
        completed_hops=2,
        max_tool_hops=2,
    )


def test_unread_chunks_are_ordered_by_pending_section_and_skip_covered() -> None:
    """Only unread chunks are candidates; the requisites slice outranks force majeure."""
    body = (
        "Форс-мажор: стороны освобождаются от ответственности.\n"
        "Реквизиты сторон: Заказчик ООО «Ромашка», БИК UNBSBY2X.\n"
        "Подписи сторон."
    )
    chunks = (
        _Chunk(index=0, start=0, end=54),
        _Chunk(index=1, start=55, end=110),
        _Chunk(index=2, start=111, end=len(body)),
    )

    selected = ValueGroundingPolicy.select_unread_chunks(
        chunks,
        body=body,
        covered=frozenset({"chunk:0"}),
        pending=("bank",),
        limit=2,
    )

    assert [chunk.index for chunk in selected] == [1, 2]


def test_covered_chunks_are_the_stop_signal() -> None:
    """When every chunk is covered the search plans nothing (source exhausted)."""
    body = "Реквизиты: р/с BY00UNBS00000000000000000000."
    chunks = (_Chunk(index=0, start=0, end=len(body)),)

    selected = ValueGroundingPolicy.select_unread_chunks(
        chunks,
        body=body,
        covered=frozenset({"chunk:0"}),
        pending=("bank",),
        limit=3,
    )

    assert selected == ()
