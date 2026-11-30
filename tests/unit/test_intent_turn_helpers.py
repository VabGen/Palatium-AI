# tests/unit/test_intent_turn_helpers.py

"""Implicit per-turn extract admission at the enqueue call site (060, 080)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import pytest

from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.application.services.intent_turn_helpers import (
    derive_session_title,
    enqueue_turn_extract,
    resolved_turn_kind,
)
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.prompting.fences import sanitize_user_text
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult


class _RecordingConsolidation:
    def __init__(self) -> None:
        self.calls: list[dict[str, str | None]] = []

    async def enqueue(
        self,
        *,
        thread_id: str,
        task_id: str,
        user_id: str | None = None,
        org_id: str | None = None,
    ) -> str:
        self.calls.append({"thread_id": thread_id, "task_id": task_id, "user_id": user_id, "org_id": org_id})
        return "queued"


def _state(task_kind: str, *, user_text: str | None = None) -> AgentGraphState:
    state: dict[str, Any] = {"routing_intent": SimpleNamespace(task_kind=task_kind)}
    if user_text is not None:
        state["user_text"] = user_text
    return cast("AgentGraphState", state)


@pytest.mark.asyncio()
async def test_a_turn_without_user_words_does_not_enqueue_extract() -> None:
    """Denial is now the explicit ``no_user_text``, not the shape of the answer (D3).

    A turn with no user-authored words cannot carry a fact, so it must not buy a
    MemoryKeeper LLM call. The *task kind* is no longer a reason to deny (см. golden
    ``test_memory_admission_social_name``): a name arrives on a social turn.
    """
    consolidation = _RecordingConsolidation()
    before = agent_metrics.memory_extract_skipped_count("no_user_text")

    reason = await enqueue_turn_extract(
        consolidation,
        _state("social_conversation"),
        thread_id="thread-1",
        task_id=str(uuid4()),
        user_id="user-1",
        org_id="org-1",
    )

    assert reason == "no_user_text"
    assert consolidation.calls == []
    assert agent_metrics.memory_extract_skipped_count("no_user_text") == before + 1


@pytest.mark.asyncio()
async def test_substantive_turn_enqueues_once() -> None:
    consolidation = _RecordingConsolidation()
    task_id = str(uuid4())

    reason = await enqueue_turn_extract(
        consolidation,
        _state("knowledge_request", user_text="сравни условия аренды"),
        thread_id="thread-2",
        task_id=task_id,
        user_id="user-2",
        org_id=None,
    )

    assert reason == "admitted"
    assert consolidation.calls == [
        {"thread_id": "thread-2", "task_id": task_id, "user_id": "user-2", "org_id": None},
    ]


class _SpyLogger:
    """Записывает ``(level, event, fields)`` без глобального фильтра structlog."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, object]]] = []

    def info(self, event: str, **fields: object) -> None:
        self.calls.append(("info", event, fields))

    def warning(self, event: str, **fields: object) -> None:
        self.calls.append(("warning", event, fields))

    def memory_events(self) -> list[tuple[str, dict[str, object]]]:
        return [(event, fields) for _, event, fields in self.calls if event.startswith("memory_extract.")]


@pytest.fixture()
def spy_helpers_logger(monkeypatch: pytest.MonkeyPatch) -> _SpyLogger:
    from palatium_ai.application.services import intent_turn_helpers

    recorder = _SpyLogger()
    monkeypatch.setattr(intent_turn_helpers, "logger", recorder)
    return recorder


@pytest.mark.asyncio()
async def test_a_plain_admit_is_visible_in_the_log(spy_helpers_logger: _SpyLogger) -> None:
    """A plain admit used to log nothing at all: the audit table read ``no_data``.

    Only the two profile reasons and the skips had an event, so a window full of ordinary
    admissions looked like "admission was never consulted" (H0 finding 5). The decision
    needs one row per admitted turn, not just the interesting ones.
    """
    reason = await enqueue_turn_extract(
        _RecordingConsolidation(),
        _state("knowledge_request", user_text="сравни условия аренды"),
        thread_id="thread-4",
        task_id=str(uuid4()),
        user_id="user-4",
        org_id=None,
    )

    events = spy_helpers_logger.memory_events()
    assert reason == "admitted"
    assert [name for name, _ in events] == ["memory_extract.admitted"]
    name, fields = events[0]
    assert name == "memory_extract.admitted"
    assert fields["reason"] == "admitted"
    assert fields["task_kind"] == "knowledge_request"


@pytest.mark.asyncio()
async def test_a_profile_capture_is_not_double_counted_as_a_plain_admit(spy_helpers_logger: _SpyLogger) -> None:
    """One admitted turn = one admission row; a slot is an annotation, not a second admit."""
    await enqueue_turn_extract(
        _RecordingConsolidation(),
        _state("social_conversation", user_text="меня зовут геннадий"),
        thread_id="thread-5",
        task_id=str(uuid4()),
        user_id="user-5",
        org_id=None,
    )

    events = spy_helpers_logger.memory_events()
    assert [name for name, _ in events] == ["memory_extract.profile_capture"]
    assert events[0][1]["slot"] == "user.preferred_name"


@pytest.mark.asyncio()
async def test_missing_consolidation_is_not_an_error() -> None:
    reason = await enqueue_turn_extract(
        None,
        _state("knowledge_request"),
        thread_id="thread-3",
        task_id=str(uuid4()),
        user_id=None,
        org_id=None,
    )

    assert reason == "disabled"


def test_resolved_turn_kind_prefers_routing_intent_then_classification() -> None:
    routed = cast("AgentGraphState", {"routing_intent": SimpleNamespace(task_kind="tool_execution")})
    assert resolved_turn_kind(routed) == "tool_execution"

    classified = cast(
        "AgentGraphState",
        {
            "classification": IntentTaskResult(
                task_id=str(uuid4()),
                agent_role="intent_classifier",
                status="success",
                confidence=0.9,
                output=IntentClassifierOutput(
                    task_kind="knowledge_request",
                    requires_mcp=False,
                    confidence=0.9,
                    reasoning="test",
                ),
            )
        },
    )
    assert resolved_turn_kind(classified) == "knowledge_request"


def test_resolved_turn_kind_defaults_to_clarification() -> None:
    """A turn that never reached classification cannot be recalled as a fact."""
    empty: dict[str, Any] = {}
    assert resolved_turn_kind(cast("AgentGraphState", empty)) == "clarification_needed"


def test_a_message_without_words_leaves_the_title_unset() -> None:
    """No words is "no title yet", not an English placeholder (F26).

    ``touch_session`` only fills an empty title, so a truthy placeholder did not just put a
    literal into a non-English UI — it froze the session under it: later messages could never
    name it. ``None`` keeps the column empty, the next message with words sets it, and the
    empty state is rendered by the client catalog (``sidebar.untitled``).

    The invisible-only case is the pipeline's: ``sanitize_user_text`` (the input boundary,
    ``intent_service`` line 475) drops those code points, so the title sees an empty string.
    The helper is not a second sanitizer.
    """
    assert derive_session_title("   ") is None
    assert derive_session_title("\n\t ") is None
    assert derive_session_title(sanitize_user_text("\u200b\u200c\ufeff")) is None
    assert derive_session_title("") is None


def test_the_title_is_the_first_utterance_and_is_capped() -> None:
    """One owner for the text: the person's own words, whitespace collapsed, 80 glyphs."""
    assert derive_session_title("  как   меня\nзовут? ") == "как меня зовут?"
    long_text = "слово " * 40
    title = derive_session_title(long_text)
    assert title is not None
    assert title.startswith("слово")
    assert len(title) == 80
