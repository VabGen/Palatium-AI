"""W0: AnswerSource closed set + policy stub (ADR 0032 / SPEC-008).

No Continuity/Planner behavior — only the contract ratchet.
"""

from __future__ import annotations

from typing import get_args

from palatium_ai.domain.policies.answer_source import AnswerSourcePolicy
from palatium_ai.domain.types.axes import (
    ANSWER_SOURCE_DEFAULT,
    ANSWER_SOURCES,
    AnswerSource,
)


def test_answer_source_closed_set() -> None:
    expected = {
        "none",
        "thread_attachments",
        "edms_corpus",
        "knowledge_corpus",
        "dialog_transcript",
        "memory_facts",
    }
    assert frozenset(get_args(AnswerSource)) == expected
    assert frozenset(ANSWER_SOURCES) == expected
    assert AnswerSourcePolicy.closed_sources() == expected
    assert ANSWER_SOURCE_DEFAULT == "none"
    assert ANSWER_SOURCE_DEFAULT in expected


def test_answer_source_empty_inputs_default_none() -> None:
    decision = AnswerSourcePolicy.resolve_w0_default()
    assert decision.source == "none"
    assert decision.reason == "empty_ask"
