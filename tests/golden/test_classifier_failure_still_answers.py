# tests/golden/test_classifier_failure_still_answers.py

"""SPEC-004 §8: the row a *broken* classifier must fall back to is pinned, not implied.

Live run 2026-11-25: unrelated asks came back as the same «уточните запрос» line because
the Intent hop failed (gateway timeout, unparsable envelope) and the graph read the absent
label through ``ContinuityPolicy``, which owns ``clarification_needed`` as its fallback.
The terminal clarify template then looked like a hardcoded answer.

This gate pins the **decision**: a failed classification keeps its failure status for
audit but arrives at the graph with the default answer row — the same row a plain
``knowledge_request`` takes, whose strategy is not ``clarify`` and whose turn is allowed
to reach a writer. A change that makes the degraded turn clarify again must edit this
file in the same PR, which is the review point.
"""

from __future__ import annotations

from typing import Any

from palatium_ai.application.orchestration import nodes, policy, selectors
from palatium_ai.domain.agents.intent import IntentTaskResult


def _failed_classification() -> IntentTaskResult:
    return IntentTaskResult(
        task_id="task-1",
        agent_role="intent_classifier",
        status="failure",
        confidence=0.0,
        requires_review=True,
        output=nodes._degraded_intent_output(),
        error="TimeoutError",
    )


def _state() -> dict[str, Any]:
    return {
        "task_id": "task-1",
        "thread_id": "thread-1",
        "user_text": "сравни условия двух договоров",
        "response_locale": "ru-RU",
        "classification": _failed_classification(),
    }


def test_the_degraded_row_is_the_default_answer_row() -> None:
    state = _state()

    assert selectors.resolved_task_kind(state) == "knowledge_request"
    row = policy.turn_policy(selectors.resolved_task_kind(state))
    assert row.strategy != "clarify", "a broken classifier must not answer with a question"
    assert row.writer is not None, "the degraded turn still owes an authored answer"


def test_the_degraded_turn_goes_on_to_the_pipeline() -> None:
    """Not memory, not identity, not a file-choice card: the answer pipeline runs."""
    assert nodes.route_after_intent(_state()) == nodes.GRAPH_NODE_CONTINUATION


def test_the_failure_stays_visible_in_the_audit() -> None:
    classification = _state()["classification"]
    assert classification is not None
    assert classification.status == "failure"
    assert classification.requires_review is True
    assert classification.output is not None
    assert classification.output.grounding == "optional", "never claim a document was read"
    assert classification.output.attachment_scope == "single", (
        "failed classifier must not whole_set every thread file into the writer"
    )
