"""I7 — the file is never blamed without a measurement.

Rule: "файл пуст / нет содержимого" may be said only when the reader measured zero content
(``chars_read == 0``, equivalently ``units_total == 0 and units_read == 0``). Anything else is
``partial`` with ``missing[]`` — a statement about coverage, not a diagnosis of the file.

The production defect: a prompt instructed the model to answer "no relevant content" when
retrieval came back empty, which reads to a user as "your file is broken".

Only *string literals* are scanned (comments and docstrings are free to discuss the rule), and
a module may contain such a phrase only if it also measures the file.
"""

from __future__ import annotations

import ast
import re

from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from palatium_ai.application.orchestration import node_inputs, nodes
from palatium_ai.application.orchestration.snapshot import OrchestrationSnapshot
from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.agents.researcher import (
    CLARIFICATION_DIALOG_WITHHELD,
    ResearcherInput,
)
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.memory.contextualizer import (
    ContextualizerOutput,
    ContextualizerTaskResult,
)
from palatium_ai.domain.memory.turns import DialogRole, DialogTurn, DialogTurnWindow
from palatium_ai.domain.policies.continuity import EffectiveRoutingIntent
from tests.support.invariants import read_source, relative, source_files

#: User-facing verdicts about the *file itself* (not about the answer's coverage).
_BLAME = re.compile(r"файл\s+(?:пуст|поврежд\S*)|no relevant content", re.IGNORECASE)
#: The only admissible ground for such a verdict.
_MEASUREMENT = "chars_read"


def _blame_hits(path: Path) -> list[str]:
    """``line: phrase`` for every string constant that diagnoses the file.

    Prompts count, comments and docstrings do not: the rule is about what reaches the user,
    and a comment explaining the rule must stay allowed.
    """
    tree = ast.parse(read_source(path), filename=str(path))
    return [
        f"line {node.lineno}: {match.group(0)!r}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        for match in _BLAME.finditer(node.value)
    ]


def test_blame_requires_a_measurement_in_the_same_module() -> None:
    offenders: list[str] = []
    for path in source_files():
        hits = _blame_hits(path)
        if hits and _MEASUREMENT not in read_source(path):
            offenders.append(f"{relative(path)} ({hits[0]})")
    assert not offenders, (
        "I7: a file is diagnosed without a measurement in "
        f"{offenders}. Say 'partial + missing[]' unless chars_read == 0, and let the reader "
        "measure it (SPEC-001 §4: Coverage comes from safe_text, never from the model)."
    )


# --- The same rule for the conversation itself -------------------------------------------
#
# Live 2026-11-30 (``thread-3553d03a``): «покажи сводку всей истории диалога» over an 11-turn
# thread answered «Предыдущих сообщений в этой ветке диалога нет». The transcript existed; the
# orchestration had hidden it. `trust_prior_for_workers=False` (the rewrite gate rejected the
# model's paraphrase of the ask — correctly) was read as "hide the dialog too", so the worker
# reasoned over an empty history and described a conversation nobody had read. A claim about
# the dialog is a measurement claim, exactly like `chars_read == 0` about a file: the model may
# make it only over a transcript it actually received.

_ASK = "покажи сводку всей истории диалога"


def _turn(role: DialogRole, content: str, *, seq: int) -> DialogTurn:
    return DialogTurn(
        id=uuid4(),
        thread_id="thread-i7",
        role=role,
        content=content,
        seq=seq,
        created_at=datetime.now(UTC),
    )


def _window() -> DialogTurnWindow:
    return DialogTurnWindow(
        thread_id="thread-i7",
        turns=(
            _turn("user", "первый вопрос", seq=0),
            _turn("assistant", "первый ответ", seq=1),
        ),
    )


def _routing(*, trust: bool) -> EffectiveRoutingIntent:
    return EffectiveRoutingIntent(
        task_kind="knowledge_request",
        requires_mcp=False,
        grounding="optional",
        continuation_kind="format",
        trust_prior_for_workers=trust,
        reasoning="test",
    )


def _state(
    *,
    trust: bool,
    refers_to_prior: bool,
    window: DialogTurnWindow | None,
) -> dict[str, object]:
    """Just enough real state for ``build_researcher_input``: no mocks of the seam."""
    classification = IntentTaskResult(
        task_id="task-i7",
        agent_role="intent_classifier",
        status="success",
        confidence=0.9,
        output=IntentClassifierOutput(
            task_kind="knowledge_request",
            requires_mcp=False,
            grounding="optional",
            confidence=0.9,
            reasoning="test",
        ),
    )
    contextualization = ContextualizerTaskResult(
        task_id="task-i7",
        agent_role="context_enricher",
        status="success",
        confidence=0.95,
        output=ContextualizerOutput(
            rewritten_query=_ASK,
            continuation_kind="format",
            confidence=0.95,
            refers_to_prior=refers_to_prior,
            reasoning="test",
        ),
    )
    state: dict[str, object] = {
        "task_id": "task-i7",
        "thread_id": "thread-i7",
        "user_text": _ASK,
        "classification": classification,
        "contextualization": contextualization,
        "routing_intent": _routing(trust=trust),
    }
    if window is not None:
        state["dialog_window"] = window
    return state


def _researcher_input(*, dialog_withheld: bool) -> ResearcherInput:
    return ResearcherInput(
        task_id="task-i7",
        context_packet=ContextPacket(
            task_id="task-i7",
            user_text=_ASK,
            task_kind="knowledge_request",
            route="researcher",
            route_plan="reason",
            requires_mcp=False,
            execution_plan=ToolExecutionPlan(
                strategy="reason_only",
                capability="attachments",
                server_name=None,
                tool_name=None,
                requires_tool_call=False,
                rationale="test",
            ),
            context_summary="thread dialog",
            untrusted_context="",
        ),
        dialog_withheld=dialog_withheld,
    )


def test_an_ask_about_the_dialog_reaches_the_worker_with_the_transcript() -> None:
    state = _state(trust=False, refers_to_prior=True, window=_window())
    task_input = node_inputs.build_researcher_input(OrchestrationSnapshot.from_state(state), state)  # type: ignore[arg-type]

    assert task_input.dialog_withheld is False
    assert task_input.dialog_window is not None, "the user pointed at the transcript: it must travel"
    assert [turn.role for turn in task_input.dialog_window.turns] == ["user", "assistant"]
    assert task_input.prior_context is None, "the conversation is not a stale 'previous answer'"


def test_a_self_contained_ask_keeps_user_speech_without_assistant_prose() -> None:
    """055 + alive: untrusted prior drops assistant answers, not the whole thread.

    Erasing every turn made the worker invent «новый диалог» while dialog_turns still
    held the asks. User speech stays; assistant prose does not become false evidence.
    """
    state = _state(trust=False, refers_to_prior=False, window=_window())
    task_input = node_inputs.build_researcher_input(OrchestrationSnapshot.from_state(state), state)  # type: ignore[arg-type]

    assert task_input.dialog_window is not None
    assert [turn.role for turn in task_input.dialog_window.turns] == ["user"]
    assert task_input.dialog_window.turns[0].content == "первый вопрос"
    assert task_input.dialog_withheld is False
    assert task_input.prior_context is None


def test_a_missing_transcript_is_named_instead_of_described() -> None:
    state = _state(trust=False, refers_to_prior=True, window=None)
    task_input = node_inputs.build_researcher_input(OrchestrationSnapshot.from_state(state), state)  # type: ignore[arg-type]

    assert task_input.dialog_withheld is True, "no transcript in state => the worker must not speak"


@pytest.mark.asyncio()
async def test_the_researcher_asks_for_the_transcript_instead_of_answering() -> None:
    harness = MagicMock()
    harness.execute_with_guardrails = AsyncMock(
        side_effect=AssertionError("the worker must not speak over a transcript it did not read")
    )
    agent = MagicMock()
    agent.config.role = "researcher"
    state = _state(trust=False, refers_to_prior=True, window=None)

    with (
        patch.object(nodes, "OrchestrationSnapshot") as snapshot,
        patch(
            "palatium_ai.application.orchestration.node_inputs.build_researcher_input",
            return_value=_researcher_input(dialog_withheld=True),
        ),
    ):
        snapshot.from_state.return_value = MagicMock(thread_id="thread-i7")
        update = await nodes.researcher_node(state, agent, harness)  # type: ignore[arg-type]

    assert update["requires_clarification"] is True
    assert update["clarification_reason"] == CLARIFICATION_DIALOG_WITHHELD
    assert "clarification_question" not in update, "the node must not author the question"
    harness.execute_with_guardrails.assert_not_called()

    # The sentence the user sees is the locale map's, so the same state answers in English,
    # and it reaches the document through the formatter without a model call.
    merged: dict[str, object] = {**state, **update}
    for locale, needle in (("ru-RU", "историю"), ("en-US", "transcript")):
        rendered = nodes._formatter_clarification_result(cast("AgentGraphState", {**merged, "response_locale": locale}))
        assert rendered is not None
        assert rendered[1].output is not None
        assert needle in rendered[1].output.plain_text()
