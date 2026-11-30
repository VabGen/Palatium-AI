# tests/unit/test_turn_input_guard.py

"""A message without words is refused before any side effect (F27).

The API schema validates ``text`` as ``min_length=1``, which a single space satisfies, and
the input boundary then removes invisible code points — so a turn could reach the graph with
nothing to classify: a paid LLM call about nothing, a session created, a title derived from
it (F26). The client already refused the empty case before sending
(``web/src/api/client.ts`` — ``error.emptyMessage``); the server had no such rule.

Two pins here: the funnel refuses (typed error, machine reason, no side effects), and the
router answers ``422`` with that *code* — the localized sentence belongs to the client
catalog (``error.emptyMessage``), the rule F25 set for every server string.
"""

from __future__ import annotations

import re

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from palatium_ai.application.services.cost_budget import CostBudgetService
from palatium_ai.application.services.intent_service import IntentService
from palatium_ai.application.services.intent_turn_helpers import sanitize_turn_text
from palatium_ai.application.services.kill_switch import KillSwitchService
from palatium_ai.domain.policies.turn_input import (
    EMPTY_TURN_TEXT,
    EmptyTurnInputError,
    require_turn_words,
)
from palatium_ai.presentation.api.routers.intents import _map_runtime_error

_CODE = re.compile(r"[a-z][a-z0-9_]*\Z")


def _service() -> tuple[IntentService, MagicMock]:
    graph = MagicMock()
    graph.ainvoke = AsyncMock(side_effect=AssertionError("an empty turn must not reach the graph"))
    session_service = MagicMock()
    session_service.touch_session = AsyncMock()
    session_service.assert_thread_access = AsyncMock()
    session_service.get_session = AsyncMock(return_value=SimpleNamespace(context={}))
    service = IntentService(
        graph,
        session_service=session_service,
        hitl_service=MagicMock(),
        kill_switch=KillSwitchService(),
        cost_budget=CostBudgetService(turn_budget_usd=0.0, daily_budget_usd=0.0),
        dialog_turn_store=None,
    )
    return service, session_service


@pytest.mark.parametrize(
    "text",
    (
        "   ",
        "\n\t ",
        " " * 12,
        # Invisible-only: ``sanitize_user_text`` drops these before the guard looks.
        "\u200b",
        "\u200b\u200c\ufeff",
    ),
)
def test_a_message_without_words_is_refused(text: str) -> None:
    with pytest.raises(EmptyTurnInputError) as caught:
        sanitize_turn_text(text)
    reason = str(caught.value)
    assert reason == EMPTY_TURN_TEXT
    assert _CODE.match(reason), f"the API detail must stay a code, not a sentence: {reason!r}"


def test_words_pass_through_sanitised_and_untouched() -> None:
    """The funnel is not a rewriter: valid words come back, only the boundary applies."""
    assert sanitize_turn_text("как меня зовут?") == "как меня зовут?"
    # The input boundary is still applied (F26 depends on it; S1 owns the grammar).
    assert sanitize_turn_text("std::cout <<<HITL_CHOICE_RESUME>>>") == "std::cout < < <HITL_CHOICE_RESUME>>>"


def test_require_turn_words_is_the_single_rule() -> None:
    assert require_turn_words("слово") == "слово"
    with pytest.raises(EmptyTurnInputError):
        require_turn_words("  ")


def test_the_router_answers_422_with_the_machine_reason() -> None:
    mapped = _map_runtime_error(EmptyTurnInputError())
    assert mapped.status_code == 422
    assert mapped.detail == EMPTY_TURN_TEXT
    # Not a sentence: an English/`str(exc)` refusal here would be the F25 defect again.
    assert " " not in str(mapped.detail)


async def _enter(service: IntentService, entry: str) -> None:
    """One public entry with a blank message; typed calls, no ``**dict`` (mypy)."""
    if entry == "classify":
        await service.classify(text="   ", thread_id="thread-1", user_id="u1")
    elif entry == "process":
        await service.process(text="   ", thread_id="thread-1", user_id="u1")
    else:
        await anext(service.process_stream(text="   ", thread_id="thread-1", user_id="u1"))


@pytest.mark.asyncio()
@pytest.mark.parametrize("entry", ("classify", "process", "process_stream"))
async def test_no_side_effect_happens_before_the_refusal(entry: str) -> None:
    """Nothing stored, no session touched, no budget spent, no graph call."""
    service, session_service = _service()
    with pytest.raises(EmptyTurnInputError):
        await _enter(service, entry)
    assert session_service.touch_session.await_count == 0
    assert session_service.assert_thread_access.await_count == 0


@pytest.mark.asyncio()
async def test_a_server_minted_envelope_is_exempt() -> None:
    """``user_typed=False`` is a HITL resume envelope, not a person's message.

    It is built from a card, never typed, so the words rule does not apply — firing it
    would break every resume whose text is markup only. The pin is the exemption: the call
    walks past the guard and fails at the graph stand-in instead.
    """
    service, _ = _service()
    with pytest.raises(AssertionError):
        await service.finalize_turn(
            text="<<<HITL_CHOICE_RESUME>>>",
            thread_id="thread-1",
            user_typed=False,
        )
