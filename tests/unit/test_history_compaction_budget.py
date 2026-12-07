"""Writer dialog token budget: overflow → extractive compaction (I23)."""

from __future__ import annotations

from palatium_ai.domain.dialog.history import limit_history_with_compaction
from palatium_ai.domain.dialog.messages import Message


def _msg(role: str, content: str) -> Message:
    origin = "user_typed" if role == "user" else "history"
    return Message(role=role, origin=origin, content=content)  # type: ignore[arg-type]


def test_within_budget_returns_all_turns() -> None:
    messages = (_msg("user", "a"), _msg("assistant", "b"), _msg("user", "c"))
    kept = limit_history_with_compaction(messages, max_tokens=500)
    assert kept == messages


def test_overflow_emits_compaction_with_early_needle() -> None:
    early = "KEEP-ME-EARLY"
    messages = [
        _msg("user", early),
        _msg("assistant", "ack"),
    ]
    for index in range(8):
        messages.append(_msg("user", f"u{index}"))
        messages.append(_msg("assistant", "Z" * 300))
    compacted = limit_history_with_compaction(tuple(messages), max_tokens=120)
    assert any(message.origin == "compaction" for message in compacted)
    blob = "\n".join(message.content for message in compacted)
    assert early in blob


def test_newest_alone_oversized_returns_empty() -> None:
    huge = _msg("assistant", "Q" * 8_000)
    assert limit_history_with_compaction((huge,), max_tokens=10) == ()
