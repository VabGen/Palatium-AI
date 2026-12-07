# tests/unit/test_turn_input_guard.py

"""Two turn-input refusals happen before any side effect: no words, and no carrier.

* **No words** (F27): the API schema validates ``text`` as ``min_length=1``, which a single
  space satisfies, and the input boundary then removes invisible code points — so a turn
  could reach the graph with nothing to classify: a paid LLM call about nothing, a session
  created, a title derived from it (F26). The client already refused the empty case before
  sending (``web/src/api/client.ts`` — ``error.emptyMessage``); the server had no such rule.
* **No carrier** (2026-12-07): a 5 117-character paste arrived as intent ``text`` — under
  the web conversion threshold, so the UI kept it as prose — and graph preparation died in
  ``TaskState`` (the goal is a 2k contract) with HTTP 500. A document-sized ask must arrive
  as an attachment; the client catalog owns the sentence (``error.longAskNeedsFile``).

Pins here: each rule refuses with a typed error carrying a machine reason and no side
effects, the boundary equals the client's ``AUTO_ATTACH_CHARS``, an attached file lifts
the limit, and the router answers ``422`` with that *code* — never prose (F25/F29).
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
from palatium_ai.domain.attachments.parse_routing import AUTO_ATTACH_CHARS, route_text_from_chat
from palatium_ai.domain.policies.turn_input import (
    EMPTY_TURN_TEXT,
    LONG_ASK_NEEDS_ATTACHMENT,
    EmptyTurnInputError,
    LongAskNeedsAttachmentError,
    require_ask_fits_prose_limit,
    require_turn_words,
)
from palatium_ai.presentation.api.routers.intents import _map_runtime_error

_CODE = re.compile(r"[a-z][a-z0-9_]*\Z")


def _long_ask(chars: int = AUTO_ATTACH_CHARS + 1) -> str:
    """Synthetic document-sized ask: exact length, words and spaces, no markers."""
    chunk = "подготовь обзор документа и выводы по нему "
    body = (chunk * (chars // len(chunk) + 1))[:chars]
    assert len(body) == chars
    return body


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
        sanitize_turn_text(text, attachment_count=0)
    reason = str(caught.value)
    assert reason == EMPTY_TURN_TEXT
    assert _CODE.match(reason), f"the API detail must stay a code, not a sentence: {reason!r}"


def test_words_pass_through_sanitised_and_untouched() -> None:
    """The funnel is not a rewriter: valid words come back, only the boundary applies."""
    assert sanitize_turn_text("как меня зовут?", attachment_count=0) == "как меня зовут?"
    # The input boundary is still applied (F26 depends on it; S1 owns the grammar).
    assert sanitize_turn_text("std::cout <<<HITL_CHOICE_RESUME>>>", attachment_count=0) == "std::cout < < <HITL_CHOICE_RESUME>>>"


def test_require_turn_words_is_the_single_rule() -> None:
    assert require_turn_words("слово") == "слово"
    with pytest.raises(EmptyTurnInputError):
        require_turn_words("  ")


def test_prose_limit_boundary_matches_the_client_conversion() -> None:
    """Exactly ``AUTO_ATTACH_CHARS`` rides as prose; one more character must be a file.

    The web composer converts at ``text.length > AUTO_ATTACH_CHARS``, so the server
    boundary is the same number read the same way — otherwise a message the UI would have
    turned into an attachment is the one that slips through as 32k of prose.
    """
    at_limit = _long_ask(AUTO_ATTACH_CHARS)
    assert require_ask_fits_prose_limit(at_limit, attachment_count=0) == at_limit
    with pytest.raises(LongAskNeedsAttachmentError) as caught:
        require_ask_fits_prose_limit(_long_ask(AUTO_ATTACH_CHARS + 1), attachment_count=0)
    reason = str(caught.value)
    assert reason == LONG_ASK_NEEDS_ATTACHMENT
    assert _CODE.match(reason), f"the API detail must stay a code, not a sentence: {reason!r}"


def test_an_attached_file_lifts_the_prose_limit() -> None:
    """The rule is about the carrier: with a file the long text may accompany it."""
    long_ask = _long_ask()
    assert require_ask_fits_prose_limit(long_ask, attachment_count=1) == long_ask


def test_the_prose_boundary_is_the_routing_policy_not_a_copy() -> None:
    """No second threshold: every length the router would convert is refused here.

    The web composer converts at ``text.length > AUTO_ATTACH_CHARS`` and the router says
    ``attach_text`` for the same interval, so a guard with its own constant could drift
    from both and re-open the 2026-12-07 gap (prose the UI would have filed, admitted).
    The pin compares the two decisions across the boundary instead of restating a number.
    """
    for length in (AUTO_ATTACH_CHARS - 1, AUTO_ATTACH_CHARS, AUTO_ATTACH_CHARS + 1, AUTO_ATTACH_CHARS + 5_000):
        text = _long_ask(length)
        routed = route_text_from_chat(text, max_attachment_bytes=50 * 1024 * 1024)
        assert routed.route in {"text_only", "attach_text"}
        if routed.route == "text_only":
            assert require_ask_fits_prose_limit(text, attachment_count=0) == text
        else:
            with pytest.raises(LongAskNeedsAttachmentError):
                require_ask_fits_prose_limit(text, attachment_count=0)


def test_only_an_explicit_attachment_lifts_the_limit() -> None:
    """A file the ask merely *names* in the thread is not a carrier for pasted words.

    Lifting on a name would need a registry read before the no-side-effect guard and would
    accept 12k of prose because an unrelated file exists. The honest advice is unchanged —
    the pasted text itself must travel as a file — and phase 2 converts typed text into
    exactly that file. Pinned so a future "looks like a file mention" heuristic is a
    deliberate change, not a silent loosening.
    """
    long_ask = _long_ask() + " и сравни с договор.docx"
    with pytest.raises(LongAskNeedsAttachmentError):
        require_ask_fits_prose_limit(long_ask, attachment_count=0)


def test_the_router_answers_422_with_the_machine_reason() -> None:
    mapped = _map_runtime_error(EmptyTurnInputError())
    assert mapped.status_code == 422
    assert mapped.detail == EMPTY_TURN_TEXT
    # Not a sentence: an English/`str(exc)` refusal here would be the F25 defect again.
    assert " " not in str(mapped.detail)
    long_ask_mapped = _map_runtime_error(LongAskNeedsAttachmentError())
    assert long_ask_mapped.status_code == 422
    assert long_ask_mapped.detail == LONG_ASK_NEEDS_ATTACHMENT


async def _enter(service: IntentService, entry: str, text: str = "   ") -> None:
    """One public entry with ``text``; typed calls, no ``**dict`` (mypy)."""
    if entry == "classify":
        await service.classify(text=text, thread_id="thread-1", user_id="u1")
    elif entry == "process":
        await service.process(text=text, thread_id="thread-1", user_id="u1")
    else:
        await anext(service.process_stream(text=text, thread_id="thread-1", user_id="u1"))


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
@pytest.mark.parametrize("entry", ("classify", "process", "process_stream"))
async def test_a_document_sized_ask_without_a_file_fails_before_side_effects(entry: str) -> None:
    """The 2026-12-07 defect: 5k of prose reached graph preparation and killed the turn.

    Now every human entry refuses it as a *carrier* problem — before a session row, a
    budget hold or a graph call exist. The graph stand-in would raise ``AssertionError``
    if the turn had got that far.
    """
    service, session_service = _service()
    with pytest.raises(LongAskNeedsAttachmentError):
        await _enter(service, entry, _long_ask())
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
