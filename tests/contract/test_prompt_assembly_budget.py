"""I5 contract: assembly is whole messages plus a declared budget — never clipped text.

The invariant test pins ``clear_tool_results`` on a three-message history. This file pins the
budget carrier (``PromptAssembly``) and the edges of clearing: order, counts, the last-N
window, and the fact that the input list is not mutated in place.
"""

from __future__ import annotations

import pytest

from pydantic import ValidationError

from palatium_ai.application.services.context_builder import PromptAssembly, clear_tool_results
from palatium_ai.domain.dialog.messages import Message


def _tool(content: str, *, call_id: str, name: str = "договор.pdf") -> Message:
    return Message(role="tool", content=content, origin="tool_result", tool_call_id=call_id, tool_name=name)


def _user(content: str) -> Message:
    return Message(role="user", content=content, origin="user_typed")


def test_assembly_accepts_a_full_budget() -> None:
    assembly = PromptAssembly(messages=(_user("привет"),), tokens_used=10, token_budget=10)
    assert assembly.cleared_tool_results == 0
    assert assembly.compacted is False


def test_assembly_rejects_an_overrun_instead_of_truncating() -> None:
    with pytest.raises(ValidationError):
        PromptAssembly(messages=(_user("привет"),), tokens_used=11, token_budget=10)


def test_assembly_needs_at_least_one_message() -> None:
    with pytest.raises(ValidationError):
        PromptAssembly(messages=(), tokens_used=0, token_budget=10)


def test_cleared_count_cannot_exceed_the_message_count() -> None:
    with pytest.raises(ValidationError):
        PromptAssembly(messages=(_user("привет"),), tokens_used=0, token_budget=10, cleared_tool_results=2)


def test_clearing_replaces_only_tool_results() -> None:
    history = [
        _user("первый вопрос"),
        Message(role="assistant", content="ответ", origin="history"),
        _tool("ALPHA " * 10, call_id="call_1"),
        _tool("BETA " * 10, call_id="call_2"),
    ]
    cleared = clear_tool_results(history, keep_last=0)

    assert [message.content for message in cleared[:2]] == ["первый вопрос", "ответ"]
    assert cleared[2].content == "[прочитано: договор.pdf, 60 симв., доступно по запросу]"
    assert cleared[2].tool_call_id == "call_1"
    assert cleared[2].tool_name == "договор.pdf"


def test_keep_last_keeps_the_most_recent_results_verbatim() -> None:
    history = [_tool("A" * 5, call_id="call_1"), _tool("B" * 7, call_id="call_2")]
    cleared = clear_tool_results(history, keep_last=1)

    assert cleared[0].content.startswith("[прочитано:")
    assert cleared[1].content == "B" * 7


def test_keep_last_larger_than_history_changes_nothing() -> None:
    history = [_tool("A" * 5, call_id="call_1")]
    assert clear_tool_results(history, keep_last=9) == tuple(history)


def test_unknown_tool_name_is_not_invented() -> None:
    message = Message(role="tool", content="raw payload", origin="tool_result", tool_call_id="call_1")
    cleared = clear_tool_results([message], keep_last=0)
    assert cleared[0].content == "[прочитано: tool_result, 11 симв., доступно по запросу]"


def test_input_list_is_not_mutated() -> None:
    history = [_tool("A" * 5, call_id="call_1")]
    before = list(history)
    clear_tool_results(history, keep_last=0)
    assert history == before


def test_negative_keep_last_is_refused() -> None:
    with pytest.raises(ValueError, match="keep_last"):
        clear_tool_results([_tool("A", call_id="call_1")], keep_last=-1)
