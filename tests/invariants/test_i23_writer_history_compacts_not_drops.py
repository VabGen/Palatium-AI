"""I23 — writer history overflow compacts; ask is verbatim (ADR 0028 stage 3).

Silent whole-turn drop of an early constraint under a char budget is forbidden.
When the token budget cannot hold every turn, ``limit_history_with_compaction``
emits a ``system``/``compaction`` head that still carries the early needle.
The writer prompt prefers ``raw_user_text`` over a rewritten packet ask.
"""

from __future__ import annotations

import ast

from datetime import UTC, datetime
from uuid import uuid4

from palatium_ai.application.agents.formatter.config import FORMATTER_DIALOG_MAX_TOKENS
from palatium_ai.application.agents.formatter.parsing import (
    _prompt_flags,
    build_formatter_dialog_messages,
    build_formatter_user_payload,
)
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.dialog.history import limit_history_messages, limit_history_with_compaction
from palatium_ai.domain.dialog.messages import Message
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from tests.support.invariants import SRC_ROOT, read_source

_EARLY_PIN = "PIN-I23-EARLY-CONSTRAINT"
_RAW_ASK = "напомни правило из начала"
_REWRITTEN_ASK = "retrieve: early constraint reminder for retrieval routing"


def _turn(role: str, content: str, *, seq: int, thread_id: str) -> DialogTurn:
    return DialogTurn(
        id=uuid4(),
        thread_id=thread_id,
        role=role,  # type: ignore[arg-type]
        content=content,
        seq=seq,
        created_at=datetime.now(UTC),
    )


def _overflow_window() -> DialogTurnWindow:
    """Long mid turns so a 2000-char whole-turn cut would drop the early pin."""
    thread_id = "th-i23"
    turns: list[DialogTurn] = [
        _turn("user", f"правило на весь тред: всегда начинай с маркера {_EARLY_PIN}", seq=0, thread_id=thread_id),
        _turn("assistant", f"{_EARLY_PIN}. Принял правило.", seq=1, thread_id=thread_id),
    ]
    seq = 2
    # Pad with long assistant replies — same shape as conversation_hold overflow.
    for index in range(6):
        turns.append(_turn("user", f"продолжай блок {index}", seq=seq, thread_id=thread_id))
        seq += 1
        turns.append(
            _turn(
                "assistant",
                f"блок {index}: " + ("X" * 400),
                seq=seq,
                thread_id=thread_id,
            )
        )
        seq += 1
    return DialogTurnWindow(thread_id=thread_id, turns=tuple(turns), limit=40)


def _formatter_input(*, window: DialogTurnWindow | None = None) -> FormatterInput:
    packet = ContextPacket(
        task_id="i23",
        user_text=_REWRITTEN_ASK,
        task_kind="social_conversation",
        route="formatter",
        route_plan="i23",
        requires_mcp=False,
        candidate_capabilities=(),
        execution_plan=ToolExecutionPlan(
            strategy="format_only",
            requires_tool_call=False,
            rationale="i23",
        ),
        context_summary="i23",
        untrusted_context="",
    )
    return FormatterInput(
        task_id="i23",
        context_packet=packet,
        worker_summary="",
        dialog_window=window,
        refers_to_prior=True,
        raw_user_text=_RAW_ASK,
    )


def test_overflow_compacts_early_constraint_instead_of_silent_drop() -> None:
    window = _overflow_window()
    messages = tuple(
        Message(role=turn.role, origin="history" if turn.role != "user" else "user_typed", content=turn.content)
        for turn in window.turns
    )
    # Prove the regression shape: char budget can drop the early pin entirely.
    by_chars = limit_history_messages(messages, max_chars=2_000)
    assert _EARLY_PIN not in "\n".join(message.content for message in by_chars)

    # Tight token budget forces extractive compaction; early pin must survive in the head.
    tight = max(80, FORMATTER_DIALOG_MAX_TOKENS // 8)
    compacted = limit_history_with_compaction(messages, max_tokens=tight)
    blob = "\n".join(message.content for message in compacted)
    assert _EARLY_PIN in blob
    assert any(message.origin == "compaction" for message in compacted)

    # Writer owner uses the registry token budget: pin must remain (live or compacted).
    writer_view = build_formatter_dialog_messages(_formatter_input(window=window))
    writer_blob = "\n".join(message.content for message in writer_view)
    assert _EARLY_PIN in writer_blob


def test_writer_ask_prefers_raw_user_text_over_rewritten_packet() -> None:
    task = _formatter_input(window=None)
    flags = _prompt_flags(task)
    assert flags.user_text == _RAW_ASK
    assert flags.user_text != _REWRITTEN_ASK

    payload = build_formatter_user_payload(task)
    assert payload["user_text"] == _RAW_ASK


def test_writer_dialog_owner_calls_token_compaction() -> None:
    """AST guard: the writer history owner must use token compaction, not silent char cut."""
    source = read_source(SRC_ROOT / "palatium_ai/application/agents/formatter/parsing.py")
    tree = ast.parse(source)
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    assert "limit_history_with_compaction" in names
    assert "FORMATTER_DIALOG_MAX_TOKENS" in names
    # Char-budget limiter must not remain on the writer dialog path.
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id == "limit_history_messages":
                raise AssertionError("writer path still calls limit_history_messages")
            if isinstance(func, ast.Attribute) and func.attr == "limit_history_messages":
                raise AssertionError("writer path still calls limit_history_messages")
