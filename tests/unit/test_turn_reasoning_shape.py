# tests/unit/test_turn_reasoning_shape.py

"""C2a: the artifact decision's input is a *turn* field, not a metric without a turn.

The 20.11 audit could not explain the artifact card from logs
(docs/audit/dialog-audit-2026-11-20.md §6): ``artifact_created`` is a client
representation and the server-declared form existed only inside
``palatium_response_shape_total`` — a counter with no ``turn_id``. So "why did this turn
open an artifact" had no join key.

``agent.turn.reasoning`` is the per-turn record (040). Carrying the declared shape there
makes the client decision joinable to a turn. The field is required: a default would turn
"the caller forgot the axis" into a plausible ``auto``, the same silent-zero class the
reasoning audit exists to remove (C3 in harness-audit-2026-11-22.md).
"""

from __future__ import annotations

from typing import cast

import pytest

from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.application.services.turn_reasoning_audit import turn_reasoning_fields
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.content.content_document import ContentDocument, ParagraphBlock


def _result() -> FormatterTaskResult:
    document = ContentDocument(
        schema_version=1,
        locale="ru-RU",
        title="",
        blocks=(ParagraphBlock(text="Короткий ответ."),),
        actions=(),
        meta={"confidence": 1, "requires_review": False, "source_refs": [], "interaction": "none"},
    )
    return FormatterTaskResult(
        task_id="task-1",
        agent_role="formatter",
        status="success",
        confidence=0.9,
        requires_review=False,
        output=document,
    )


def test_turn_reasoning_carries_the_declared_shape() -> None:
    """The turn record must expose the same axis the artifact affordance reads."""
    fields = turn_reasoning_fields(
        cast("AgentGraphState", {}),
        _result(),
        selected_strategy="format_only",
        response_shape="prose",
    )

    assert fields["response_shape"] == "prose"


def test_an_unknown_shape_falls_back_to_auto_not_to_the_raw_string() -> None:
    """One coercion owner (``ShapeRecipePolicy``) — the log axis is the closed set."""
    fields = turn_reasoning_fields(
        cast("AgentGraphState", {}),
        _result(),
        selected_strategy="format_only",
        response_shape="not-a-shape",
    )

    assert fields["response_shape"] == "auto"


def test_the_shape_is_not_defaulted_silently() -> None:
    """A missing axis must fail at the call site, not print a plausible ``auto``."""
    with pytest.raises(TypeError):
        turn_reasoning_fields(  # type: ignore[call-arg]  # the contract is the missing argument
            cast("AgentGraphState", {}),
            _result(),
            selected_strategy="format_only",
        )
