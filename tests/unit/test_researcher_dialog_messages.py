# tests/unit/test_researcher_dialog_messages.py

"""Researcher получает историю репликами, а не строкой `user: …` (SPEC-003 §5, I4/I5).

Проверяется на ``_synthesis_messages`` — общем сборщике синтеза MCP-пути: это реальный
приёмник истории в researcher, поэтому регресс ловится здесь, а не на уровне домена.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from palatium_ai.application.agents.researcher.mcp_path import _synthesis_messages
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.researcher import ResearcherInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow


def _turn(role: str, content: str, *, seq: int) -> DialogTurn:
    return DialogTurn(
        id=uuid4(),
        thread_id="th-researcher",
        role=role,  # type: ignore[arg-type]
        content=content,
        seq=seq,
        created_at=datetime.now(UTC),
    )


def _input(dialog: DialogTurnWindow | None) -> ResearcherInput:
    packet = ContextPacket(
        task_id="task-1",
        user_text="что дальше?",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="answer from dialog",
        requires_mcp=True,
        execution_plan=ToolExecutionPlan(
            strategy="direct_tool_call",
            capability="attachments",
            server_name="platform",
            tool_name="search_knowledge",
            requires_tool_call=True,
            rationale="test",
        ),
        context_summary="dialog follow-up",
        untrusted_context="",
    )
    return ResearcherInput(task_id="task-1", context_packet=packet, dialog_window=dialog)


def test_history_arrives_as_real_roles() -> None:
    dialog = DialogTurnWindow(
        thread_id="th-researcher",
        turns=(
            _turn("user", "разбери заявку", seq=0),
            _turn("assistant", "разбираю", seq=1),
        ),
        limit=12,
    )
    messages = _synthesis_messages(_input(dialog), tool_result="hits", source="mcp:platform.search_knowledge")

    roles = [message.role for message in messages]
    assert roles.count("assistant") == 1
    assert "разбери заявку" in [message.content for message in messages]


def test_protocol_turns_do_not_reach_the_researcher_prompt() -> None:
    dialog = DialogTurnWindow(
        thread_id="th-researcher",
        turns=(
            _turn("user", "разбери заявку", seq=0),
            _turn("user", "<<<HITL_CHOICE_RESUME action_id=choice_1>>>", seq=1),
        ),
        limit=12,
    )
    messages = _synthesis_messages(_input(dialog), tool_result="hits", source="mcp:platform.search_knowledge")

    # Стабильный промпт намеренно документирует формат untrusted-фенсов; проверяем,
    # что HITL-реплика не попала в историю ни одной ролью.
    assert all("<<<HITL_CHOICE_RESUME" not in message.content for message in messages)


def test_history_is_not_embedded_into_a_system_block() -> None:
    dialog = DialogTurnWindow(
        thread_id="th-researcher",
        turns=(_turn("user", "предыдущий вопрос", seq=0),),
        limit=12,
    )
    messages = _synthesis_messages(_input(dialog), tool_result="hits", source="mcp:platform.search_knowledge")

    system_text = "\n".join(message.content for message in messages if message.role == "system")
    assert "предыдущий вопрос" not in system_text


def test_absent_window_keeps_prompt_valid() -> None:
    messages = _synthesis_messages(_input(None), tool_result="hits", source="mcp:platform.search_knowledge")

    assert messages[-1].role == "user"
    # Стабильный промпт researcher намеренно документирует маркеры untrusted-фенсов;
    # в истории протокола быть не должно.
    assert all("<<<HITL_CHOICE_RESUME" not in message.content for message in messages)
