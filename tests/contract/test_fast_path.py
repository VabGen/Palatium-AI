"""SPEC-004 contract: a question about the user never starts the pipeline.

The logged defect had "привет" crossing seven nodes and an identity answer coming from
the assistant's persona. This file pins the deterministic path the table selects for
``identity_question``: the classifier's label routes to one agentless node, that node
reads the profile and renders the answer, and no LLM, retrieval or formatter runs.

Why the classifier call is not asserted as zero: it happens *before* the label exists.
The contract that matters — and that this file pins — is that the identity answer
itself costs no model call and no hop through researcher/critic/formatter.
"""

from __future__ import annotations

import json

import pytest

from palatium_ai.application.agents.intent_classifier.parsing import parse_classifier_output
from palatium_ai.application.orchestration import nodes
from palatium_ai.application.services.turn_recall_context import TurnRecallContext, turn_recall_context
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.memory.profile_facts import PROFILE_SLOT_KEY, profile_entry_key
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from palatium_ai.domain.policies.types import TaskKind

_USER = "user-1"
_PERSONA = "Palatium AI"


class _FakeMemoryPort:
    """Returns fixed profile rows; records that the read went through the slot keys (D4)."""

    def __init__(self, rows: list[dict[str, object]]) -> None:
        self._rows = rows
        self.get_calls: list[str] = []

    async def get(self, *, namespace: tuple[str, ...], key: str) -> dict[str, object] | None:
        self.get_calls.append(key)
        for row in self._rows:
            if row.get("_entry_key") == key:
                return row
        return None

    async def list_entries(self, *, namespace: tuple[str, ...], limit: int = 32) -> list[dict[str, object]]:
        msg = "D4: the profile is read by key, not by a namespace window"
        raise AssertionError(msg)

    async def search(self, *, namespace: tuple[str, ...], query: str, limit: int = 8) -> list[dict[str, object]]:
        msg = "identity_question must not search: a profile slot is found by key (I8)"
        raise AssertionError(msg)


def _name_rows(value: str, *, trust: str = "verified", origin: str = "user_hitl") -> list[dict[str, object]]:
    return [
        {
            "_entry_key": profile_entry_key("user.preferred_name"),
            "text": "Обращаться по имени",
            "kind": "preference",
            "user_id": _USER,
            "origin": origin,
            "trust": trust,
            "confidence": 1.0,
            "value": value,
            PROFILE_SLOT_KEY: "user.preferred_name",
        }
    ]


def _classification(task_kind: TaskKind = "identity_question") -> IntentTaskResult:
    output = IntentClassifierOutput(
        task_kind=task_kind,
        requires_mcp=False,
        confidence=0.9,
        reasoning="test",
        # Alive B: unlabeled identity is fail-closed ``none``; name asks must label the axis.
        identity_ask_axis="user.preferred_name" if task_kind == "identity_question" else "none",
    )
    return IntentTaskResult(
        task_id="task-1",
        agent_role="intent_classifier",
        status="success",
        confidence=0.9,
        output=output,
    )


def _state(**overrides: object) -> dict[str, object]:
    state: dict[str, object] = {
        "task_id": "task-1",
        "thread_id": "thread-1",
        "user_text": "как меня зовут?",
        "user_id": _USER,
        "response_locale": "ru-RU",
        "classification": _classification(),
    }
    state.update(overrides)
    return state


def _correction_window() -> DialogTurnWindow:
    """Two user restatements of the same slot: the newest one supersedes the older (C5)."""
    return DialogTurnWindow(
        thread_id="thread-1",
        turns=(
            DialogTurn(thread_id="thread-1", role="assistant", content="Тебя зовут Геннадий."),
            DialogTurn(thread_id="thread-1", role="user", content="меня зовут геннадий"),
            DialogTurn(thread_id="thread-1", role="user", content="меня зовут геннадий петров"),
        ),
    )


def _recall(port: _FakeMemoryPort | None) -> TurnRecallContext:
    return TurnRecallContext(
        memory_port=port,
        thread_id="thread-1",
        query="как меня зовут?",
        user_id=_USER,
        org_id=None,
        limit=8,
        max_chars=800,
        min_confidence=0.7,
        scratchpad=None,
    )


def test_the_table_routes_identity_without_a_pipeline() -> None:
    assert nodes.route_after_intent(_state()) == "identity_reply"  # type: ignore[arg-type]


def test_profile_slot_answer_beats_memory_mutation_hitl() -> None:
    """Alive A: stated/slot capture confirms via identity_reply — never mem-save HITL."""
    save = IntentClassifierOutput(
        task_kind="tool_execution",
        requires_mcp=True,
        confidence=0.9,
        reasoning="test",
        memory_mutation="save",
        memory_text="я живу в Минске",
        memory_key="location",
    )
    state = _state(
        classification=IntentTaskResult(
            task_id="task-1",
            agent_role="intent_classifier",
            status="success",
            confidence=0.9,
            output=save,
        ),
        profile_slot_answer={"slot": "user.location", "value": "Минске"},
    )
    assert nodes.route_after_intent(state) == "identity_reply"  # type: ignore[arg-type]


def test_a_normal_question_keeps_the_pipeline() -> None:
    state = _state(classification=_classification("knowledge_request"))

    assert nodes.route_after_intent(state) == "context_enricher_continuation"  # type: ignore[arg-type]


def test_the_row_is_deterministic_and_costs_no_model_call_on_the_answer_path() -> None:
    from palatium_ai.application.orchestration import policy

    row = policy.turn_policy("identity_question")

    assert row.strategy == "memory_lookup"
    assert row.writer is None, "a stored fact has no prose author (I11)"
    # S3: the unit is the whole turn (SPEC-004 §10 п.4, вариант b) — the classifier that
    # selected this row is one call; the profile read itself is not a model request.
    assert row.max_llm_calls == 1
    assert row.grounding == "none"


@pytest.mark.asyncio()
async def test_the_node_answers_from_the_profile_verbatim() -> None:
    port = _FakeMemoryPort(_name_rows("Геннадий"))

    with turn_recall_context(_recall(port)):
        result = await nodes.identity_reply_node(_state())  # type: ignore[arg-type]

    formatted = result["formatted"]
    assert formatted is not None
    assert formatted.agent_role == "identity_reply", "the persona is not the writer of a user fact"
    document = formatted.output
    assert document is not None
    text = document.plain_text()
    assert "Геннадий" in text
    assert _PERSONA not in text
    assert "?" not in text, "a verified name is a statement"
    from palatium_ai.domain.memory.profile_facts import PROFILE_SLOTS

    assert len(port.get_calls) == len(PROFILE_SLOTS), "one keyed read per slot, no search, no window"


@pytest.mark.asyncio()
async def test_an_empty_profile_asks_one_question_and_invents_nothing() -> None:
    port = _FakeMemoryPort([])

    with turn_recall_context(_recall(port)):
        result = await nodes.identity_reply_node(_state())  # type: ignore[arg-type]

    document = result["formatted"].output
    assert document is not None
    text = document.plain_text()
    assert text.count("?") == 1
    assert "обращаться" in text
    assert _PERSONA not in text


@pytest.mark.asyncio()
async def test_a_correction_is_acknowledged_with_the_held_fact_not_with_a_question() -> None:
    """C5: the corrected slot is restated deterministically, and never as “sorry + question”."""
    port = _FakeMemoryPort(_name_rows("Геннадий"))

    with turn_recall_context(_recall(port)):
        result = await nodes.identity_reply_node(  # type: ignore[arg-type]
            _state(
                user_text="меня зовут геннадий петров",
                dialog_window=_correction_window(),
            )
        )

    document = result["formatted"].output
    assert document is not None
    text = document.plain_text()
    assert text.startswith("Извини")
    assert "Геннадий" in text
    assert "?" not in text, "an apology must not wrap a repeated question"


@pytest.mark.asyncio()
async def test_a_correction_without_a_stored_fact_asks_once_without_apologising() -> None:
    """C5: no fact to restate means no apology — the reply is the shipped question alone."""
    port = _FakeMemoryPort([])

    with turn_recall_context(_recall(port)):
        result = await nodes.identity_reply_node(  # type: ignore[arg-type]
            _state(
                user_text="меня зовут геннадий петров",
                dialog_window=_correction_window(),
            )
        )

    document = result["formatted"].output
    assert document is not None
    text = document.plain_text()
    assert "Извини" not in text
    assert text.count("?") == 1


@pytest.mark.asyncio()
async def test_an_uncorrected_identity_answer_has_no_apology() -> None:
    """The acknowledgement is licensed by a correction signal, not by the question shape."""
    port = _FakeMemoryPort(_name_rows("Геннадий"))

    with turn_recall_context(_recall(port)):
        result = await nodes.identity_reply_node(_state())  # type: ignore[arg-type]

    document = result["formatted"].output
    assert document is not None
    assert "Извини" not in document.plain_text()


@pytest.mark.asyncio()
async def test_personalization_off_reads_no_facts() -> None:
    """``use_memory=False`` binds ``memory_port=None`` — the reply must not surface a fact."""
    with turn_recall_context(_recall(None)):
        result = await nodes.identity_reply_node(_state())  # type: ignore[arg-type]

    document = result["formatted"].output
    assert document is not None
    assert "Геннадий" not in document.plain_text()


def test_selected_strategy_is_the_table_row_not_reason_only() -> None:
    from palatium_ai.application.orchestration import selectors

    assert selectors.selected_strategy(_state()) == "memory_lookup"  # type: ignore[arg-type]


def test_a_choice_ask_is_not_an_identity_fast_path() -> None:
    """Code owns the axis: a menu request stays a clarify turn, never a profile read."""
    payload = {
        "task_kind": "identity_question",
        "requires_mcp": False,
        "requires_user_choice": True,
        "underspecification_kind": "discrete_choice",
        "candidate_capabilities": [],
        "grounding": "none",
        "grounding_reason": "",
        "confidence": 0.9,
        "reasoning": "test",
    }

    output = parse_classifier_output(json.dumps(payload))

    assert output.task_kind == "clarification_needed"


def test_identity_axes_are_forced_by_code() -> None:
    payload = {
        "task_kind": "identity_question",
        "requires_mcp": True,
        "requires_user_choice": False,
        "underspecification_kind": "none",
        "candidate_capabilities": [],
        "grounding": "required",
        "grounding_reason": "model prose",
        "confidence": 0.9,
        "reasoning": "test",
    }

    output = parse_classifier_output(json.dumps(payload))

    assert output.requires_mcp is False
    assert output.grounding == "none"
