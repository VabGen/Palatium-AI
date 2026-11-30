"""I4 — ``role="user"`` carries only words the user typed.

Spec: ``docs/specs/SPEC-003.md`` §4. The production defect this pins: HITL resumes, memory
facts, persona and the ``<<<…>>>`` service protocol all arrived as ``user`` turns, so the
model learned from its own plumbing ("Меня зовут Palatium AI").
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from pydantic import ValidationError

from tests.support.invariants import require_module

_SPEC = "SPEC-003 §4"
_MODULE = "palatium_ai.domain.dialog.messages"
#: Every origin that is *not* the user typing. Any of them as role=user is the bug.
_SERVICE_ORIGINS = (
    "hitl_resume",
    "tool_result",
    "memory_facts",
    "memory_inferred",
    "persona",
    "history",
    "compaction",
    "turn_state",
)


def _messages() -> Any:
    return require_module(_MODULE, symbol="Message", spec=_SPEC)


@pytest.mark.parametrize("origin", _SERVICE_ORIGINS)
def test_user_role_rejects_service_origins(origin: str) -> None:
    messages = _messages()
    with pytest.raises(ValidationError):
        messages.Message(role="user", content="подтверждаю выбор", origin=origin)


def test_service_markers_never_enter_messages() -> None:
    messages = _messages()
    with pytest.raises(ValidationError):
        messages.Message(
            role="tool",
            content="<<<HITL_CHOICE_RESUME kind=clarify action_id=choice_1>>>",
            origin="hitl_resume",
        )


def test_hitl_resume_is_a_tool_message_with_its_call_id() -> None:
    messages = _messages()
    message = messages.Message(role="tool", content="approve", origin="hitl_resume", tool_call_id="call_1")
    assert (message.role, message.origin) == ("tool", "hitl_resume")
    assert message.tool_call_id == "call_1"


def test_user_words_keep_their_role_and_turn() -> None:
    messages = _messages()
    turn_id = uuid4()
    message = messages.Message(role="user", content="проанализируй договор", origin="user_typed", turn_id=turn_id)
    assert (message.role, message.origin, message.turn_id) == ("user", "user_typed", turn_id)


def test_assembled_turn_puts_plumbing_outside_user_role() -> None:
    """Полная сборка хода: tool-результат, факты и состояние хода — не речь пользователя."""
    builder = require_module(
        "palatium_ai.application.services.context_builder",
        symbol="build_messages",
        spec=_SPEC,
    )
    message = _messages().Message
    turn_state = require_module("palatium_ai.domain.turn.state", symbol="TurnState", spec=_SPEC).TurnState
    attachment_id = uuid4()
    state = turn_state(
        thread_id="th-i4",
        policy_version="policy-v1",
        resolved_attachments=(attachment_id,),
        active_document_id=attachment_id,
    )

    assembly = builder.build_messages(
        persona=message(role="system", origin="persona", content="Ты ассистент."),
        state=state,
        tool_results=(message(role="tool", origin="tool_result", content="тело файла", tool_call_id="call_1"),),
        user_text="что в файле?",
        token_budget=2_000,
    )

    user_messages = [item for item in assembly.messages if item.role == "user"]
    assert [item.content for item in user_messages] == ["что в файле?"]
    assert all(item.origin == "user_typed" for item in user_messages)
    assert all("<<<" not in item.content for item in assembly.messages)
