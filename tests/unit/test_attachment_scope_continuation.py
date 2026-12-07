"""N4: a continue shell over an open goal keeps the sticky fence in scope.

The Intent classifier sees «продолжай» without a file mention and labels
``attachment_focus=none``. Continuity still folds the turn into the open goal, so
withholding the only evidence the goal was formed over makes the worker answer blind
(prod N4: «продолжай» → force-majeure template). The Intent Guard must read the
continuation axis, not the bare shell word.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

from palatium_ai.application.orchestration.selectors import uploads_in_scope
from palatium_ai.domain.policies import EffectiveRoutingIntent
from palatium_ai.domain.turn.task_state import TaskState


def _state(
    *,
    user_text: str,
    continuation_kind: str,
    task_state: TaskState | None,
    focus: str = "none",
    task_kind: str = "knowledge_request",
) -> Any:
    classification = SimpleNamespace(
        output=SimpleNamespace(task_kind="social_conversation", attachment_focus=focus),
    )
    return cast(
        "Any",
        {
            "user_text": user_text,
            "classification": classification,
            "routing_intent": EffectiveRoutingIntent(
                task_kind=cast("Any", task_kind),
                continuation_kind=cast("Any", continuation_kind),
                reasoning="test",
            ),
            "task_state": task_state,
            "untrusted_context": "<<<UNTRUSTED_ATTACHMENT>>>\nДоговор\n<<<END_UNTRUSTED_ATTACHMENT>>>",
        },
    )


def test_continue_shell_over_open_goal_keeps_fence() -> None:
    state = _state(
        user_text="продолжай",
        continuation_kind="answer",
        task_state=TaskState(thread_id="t-1", user_goal="какие реквизиты договора"),
    )

    assert uploads_in_scope(state) is True


def test_new_topic_does_not_hold_sticky_fence() -> None:
    state = _state(
        user_text="продолжай",
        continuation_kind="new_topic",
        task_state=TaskState(thread_id="t-1", user_goal="какие реквизиты договора"),
    )

    assert uploads_in_scope(state) is False


def test_social_turn_without_open_goal_does_not_hold_fence() -> None:
    state = _state(
        user_text="спасибо",
        continuation_kind="answer",
        task_state=None,
        task_kind="social_conversation",
    )

    assert uploads_in_scope(state) is False


def test_social_thanks_over_open_goal_still_detaches() -> None:
    """A bare «спасибо» is not a continue shell even while a goal is open."""

    state = _state(
        user_text="спасибо",
        continuation_kind="answer",
        task_state=TaskState(thread_id="t-1", user_goal="какие реквизиты договора"),
        task_kind="social_conversation",
    )

    assert uploads_in_scope(state) is False
