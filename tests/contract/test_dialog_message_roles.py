"""I4 contract: a message derives its role from where it came from.

The invariant test pins the four cases the constitution names. This file pins the rest of the
ladder — tool results and HITL resumes are ``tool``, memory/persona/compaction are ``system``
— because the production defect was a *caller* choosing ``role="user"`` for plumbing, and one
unchecked combination is enough to bring it back.
"""

from __future__ import annotations

import pytest

from pydantic import ValidationError

from palatium_ai.domain.dialog.messages import Message


def test_tool_result_survives_with_its_call_id() -> None:
    message = Message(
        role="tool",
        content="[прочитано: договор.pdf, 16873 симв., доступно по запросу]",
        origin="tool_result",
        tool_call_id="call_1",
        tool_name="договор.pdf",
    )
    assert (message.role, message.origin, message.tool_call_id, message.tool_name) == (
        "tool",
        "tool_result",
        "call_1",
        "договор.pdf",
    )


@pytest.mark.parametrize("origin", ("hitl_resume", "tool_result"))
def test_instrumentation_cannot_be_an_assistant_turn(origin: str) -> None:
    """A resume or a tool payload as assistant text becomes the model's own claim."""
    with pytest.raises(ValidationError):
        Message(role="assistant", content="approve", origin=origin)  # type: ignore[arg-type]


@pytest.mark.parametrize("origin", ("memory_facts", "persona", "compaction"))
def test_facts_and_rules_are_system_not_dialog(origin: str) -> None:
    with pytest.raises(ValidationError):
        Message(role="assistant", content="User prefers to be addressed as Gennady", origin=origin)  # type: ignore[arg-type]


def test_memory_facts_as_system_is_allowed() -> None:
    message = Message(role="system", content="KNOWN FACTS: preferred name = Геннадий", origin="memory_facts")
    assert message.role == "system"


def test_service_marker_is_rejected_in_any_role() -> None:
    with pytest.raises(ValidationError):
        Message(role="system", content="<<<UNTRUSTED_HITL_LABEL>>>", origin="persona")


def test_empty_content_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Message(role="assistant", content="", origin="history")


def test_unknown_field_is_rejected() -> None:
    """A typo'd field silently dropped is how a marker or a fact leaks back in."""
    with pytest.raises(ValidationError):
        Message(role="assistant", content="ok", origin="history", payload={"x": 1})  # type: ignore[call-arg]


def test_message_is_frozen() -> None:
    message = Message(role="assistant", content="ok", origin="history")
    with pytest.raises(ValidationError):
        message.content = "rewritten"  # type: ignore[misc]
