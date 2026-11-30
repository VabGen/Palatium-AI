# tests/unit/test_turn_refusal_copy.py

"""A refusal is an answer, not a machine string (F25, MASTER_PLAN §3.1.3 п.22).

The defect class: ``FormatterTaskResult.error`` is a *reason code* the server reads (logs,
``session.context.last_error``, the repeat fuse), but the same field was filled with English
sentences and exception text — and three carriers printed it as the answer:

* live: the client paints ``result.error`` under a bubble with no document;
* hydrated: the persisted turn's ``content`` was that string, so a reload showed it as the body;
* dialog window: the next turn's model read it as the assistant's last words.

A refusal the user triggered («Переработать», a resumed graph that returned no document) now
answers with a typed document in the turn's locale; the code stays on the result for the
machine readers. The pins here are the three carriers, not the wording.
"""

from __future__ import annotations

import re

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from palatium_ai.application.services.cost_budget import CostBudgetService
from palatium_ai.application.services.intent_service import IntentService, max_quality_revisions
from palatium_ai.application.services.intent_turn_helpers import (
    EMPTY_ASSISTANT_TURN,
    assistant_turn_content,
    response_preview,
)
from palatium_ai.application.services.kill_switch import KillSwitchService
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.hitl.copy import HitlCopyPolicy
from palatium_ai.domain.memory.turns import DialogTurn

_CODE = re.compile(r"[a-z][a-z0-9_]*\Z")


def _service(context: dict[str, object]) -> IntentService:
    """IntentService over an unattached graph: only the pre-graph refusal branches run."""
    graph = MagicMock()
    graph.ainvoke = AsyncMock(side_effect=AssertionError("the refusal branch must not call the graph"))
    session_service = MagicMock()
    session_service.get_session = AsyncMock(return_value=SimpleNamespace(context=context))
    session_service.touch_session = AsyncMock()
    session_service.assert_thread_access = AsyncMock()
    return IntentService(
        graph,
        session_service=session_service,
        hitl_service=MagicMock(),
        kill_switch=KillSwitchService(),
        cost_budget=CostBudgetService(turn_budget_usd=0.0, daily_budget_usd=0.0),
        dialog_turn_store=None,
    )


async def _revise(context: dict[str, object]) -> FormatterTaskResult:
    turn = await _service(context).revise_after_quality_reject(
        thread_id="thread-1",
        task_id="task-1",
        user_id="u1",
        feedback="перепиши короче",
    )
    return turn.result


def _document_text(result: FormatterTaskResult) -> str:
    assert result.output is not None, "a refusal owes the user an answer, not an empty bubble"
    return result.output.plain_text(4000)


@pytest.mark.asyncio()
async def test_revision_without_a_stored_request_answers_in_the_turn_locale() -> None:
    """No stored request is a fact about the thread, said in the thread's language."""
    result = await _revise({"response_locale": "ru-RU"})

    text = _document_text(result)
    assert "Нечего перерабатывать" in text
    assert "Cannot revise" not in text, "the English literal is back in the answer body"
    assert result.status == "failure"
    assert result.hitl_cards == ()


@pytest.mark.asyncio()
async def test_the_revision_limit_refusal_names_the_bound_that_was_hit() -> None:
    result = await _revise(
        {
            "response_locale": "ru-RU",
            "effective_user_text": "сделай выжимку",
            "quality_revision_count": str(max_quality_revisions() + 5),
        }
    )

    text = _document_text(result)
    assert "Лимит доработок" in text
    assert str(max_quality_revisions()) in text, "the answer must name the bound it hit"
    assert "Quality revision limit reached" not in text


@pytest.mark.asyncio()
async def test_the_refusal_error_field_is_a_code_not_a_sentence() -> None:
    """The machine field feeds logs and the repeat fuse; prose there was the defect."""
    cases: list[tuple[dict[str, object], str]] = [
        ({"response_locale": "ru-RU"}, "revision_source_missing"),
        (
            {
                "response_locale": "ru-RU",
                "effective_user_text": "сделай выжимку",
                "quality_revision_count": str(max_quality_revisions() + 5),
            },
            "revision_limit_reached",
        ),
    ]
    for context, code in cases:
        result = await _revise(context)
        assert result.error == code
        assert result.error is not None
        assert _CODE.match(result.error), f"not a closed code: {result.error!r}"


@pytest.mark.asyncio()
async def test_live_hydrated_and_dialog_carriers_show_the_same_answer() -> None:
    """The bubble, the reloaded turn and the next turn's model read one sentence."""
    result = await _revise({"response_locale": "ru-RU"})

    document_text = _document_text(result)
    transcript = assistant_turn_content(result)

    assert transcript
    assert document_text.splitlines()[0] in transcript
    assert "revision_source_missing" not in transcript
    assert "revision_source_missing" not in document_text


@pytest.mark.asyncio()
async def test_a_turn_without_a_document_is_not_dialogue_and_has_no_preview() -> None:
    """Last-ditch guard: if a result still has no answer, its code never becomes content."""
    empty = FormatterTaskResult(
        task_id="t-1",
        agent_role="formatter",
        status="failure",
        confidence=0.0,
        output=None,
        error="Quality revision limit reached (5)",
    )

    assert assistant_turn_content(empty) == EMPTY_ASSISTANT_TURN
    assert response_preview(empty) == ""


@pytest.mark.asyncio()
async def test_a_turn_without_a_document_and_without_a_reason_still_has_content() -> None:
    """``DialogTurn.content`` is ``min_length=1``: ``error=None`` used to make the append fail.

    The failure mapping in ``agent_bridge`` may pass no ``error`` at all (``output=None``,
    ``error=None``). ``error or ""`` was an empty body, which ``DialogTurn`` rejects — the turn
    that carried the failure could not be persisted. The guard is the same one: content is a
    neutral marker, never a machine field.
    """
    empty = FormatterTaskResult(
        task_id="t-1",
        agent_role="formatter",
        status="failure",
        confidence=0.0,
        output=None,
    )

    content = assistant_turn_content(empty)
    assert content == EMPTY_ASSISTANT_TURN
    assert DialogTurn(thread_id="thread-1", role="assistant", content=content).content == content


def test_the_copy_owner_answers_english_without_a_cyrillic_hint() -> None:
    """One owner, two languages: the locale decides, never the call site."""
    english = HitlCopyPolicy.answer_unavailable(locale="en-US")
    russian = HitlCopyPolicy.answer_unavailable(locale="ru-RU")
    und_cyrillic = HitlCopyPolicy.answer_unavailable(locale="und", prose_hint="покажи договор")

    assert english.heading == "The answer was not assembled"
    assert russian.heading == "Не удалось собрать ответ"
    assert und_cyrillic.heading == russian.heading, "an und locale with Russian prose owes Russian chrome"
