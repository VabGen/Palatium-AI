"""Sprint B: new_topic must not feed scratchpad task asks into worker hints."""

from __future__ import annotations

from typing import cast

from palatium_ai.application.orchestration.selectors import worker_memory_hints
from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.domain.memory.recall import MemoryHit, MemoryRecallBundle
from palatium_ai.domain.policies.continuity import EffectiveRoutingIntent


def _state(*, kind: str, hits: tuple[MemoryHit, ...]) -> AgentGraphState:
    intent = EffectiveRoutingIntent(
        task_kind="knowledge_request",
        requires_mcp=False,
        requires_user_choice=False,
        underspecification_kind="none",
        candidate_capabilities=("draft",),
        continuation_kind=kind,  # type: ignore[arg-type]
        prior_context=None,
        trust_prior_for_workers=kind in {"answer", "format"},
        reasoning="test",
        confidence=0.9,
        grounding="optional",
    )
    return cast(
        "AgentGraphState",
        {
            "routing_intent": intent,
            "memory_recall": MemoryRecallBundle(thread_id="t1", hits=hits, max_items=8, max_chars=2000),
        },
    )


def test_new_topic_drops_scratchpad_fact_pins_keeps_preference() -> None:
    hits = (
        MemoryHit(text="сравни файлы договор", kind="fact", score=10, source="scratchpad"),
        MemoryHit(text="зови меня Гена", kind="preference", score=9, source="scratchpad"),
        MemoryHit(text="любит таблицы", kind="preference", score=8, source="medium"),
    )
    hints = worker_memory_hints(_state(kind="new_topic", hits=hits))
    assert "сравни файлы договор" not in hints
    assert "зови меня Гена" in hints
    assert "любит таблицы" in hints


def test_trusted_answer_keeps_scratchpad_asks() -> None:
    hits = (MemoryHit(text="сравни файлы договор", kind="fact", score=10, source="scratchpad"),)
    hints = worker_memory_hints(_state(kind="answer", hits=hits))
    assert hints == ("сравни файлы договор",)
