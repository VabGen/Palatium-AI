"""Живое подключение контекста хода к Formatter (SPEC-003 §4, SPEC-005 §4, SPEC-002 §4).

Три шва, которые здесь закреплены фактом:

1. ``build_formatter_input`` берёт ``profile_facts`` и ``turn_state`` из измеренного
   состояния графа — форматер не ходит в хранилище сам;
2. профиль читается ровно один раз на ход — по каноническим ключам слотов (D4), без
   namespace-окна, и только при включённой персонализации (``use_memory``);
3. отрендеренные блоки доезжают до системного тира промпта (``KNOWN FACTS`` /
   ``ACTIVE DOCUMENT``), а не теряются в пути.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest

from palatium_ai.application.agents.formatter.parsing import build_formatter_prompt_parts
from palatium_ai.application.orchestration.node_inputs import build_formatter_input
from palatium_ai.application.orchestration.nodes import _formatter_profile_facts
from palatium_ai.application.orchestration.snapshot import OrchestrationSnapshot
from palatium_ai.application.services.turn_recall_context import TurnRecallContext, turn_recall_context
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.memory.profile_facts import PROFILE_SLOTS, ProfileFact, profile_entry_key
from palatium_ai.domain.turn.state import TurnState

_USER = "user-1"
_DOC = UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc")


class _ProfilePort:
    """Minimal ``MemoryPort`` fake: only the keyed profile read is legitimate here."""

    def __init__(self) -> None:
        self.get_calls: list[tuple[tuple[str, ...], str]] = []

    async def get(self, *, namespace: tuple[str, ...], key: str) -> dict[str, object] | None:
        self.get_calls.append((namespace, key))
        if key != profile_entry_key("user.preferred_name"):
            return None
        return {
            "_entry_key": key,
            "text": "Обращаться: Геннадий",
            "kind": "preference",
            "value": "Геннадий",
            "profile_slot": "user.preferred_name",
            "user_id": _USER,
            "origin": "user_hitl",
            "trust": "verified",
            "confidence": 1.0,
        }

    async def list_entries(self, *, namespace: tuple[str, ...], limit: int = 32) -> list[dict[str, object]]:
        raise AssertionError("D4: the profile is read by key, not by a namespace window")

    async def search(self, *, namespace: tuple[str, ...], query: str, limit: int = 8) -> list[dict[str, object]]:
        raise AssertionError("a profile read must not be a ranked search (I8)")


def _state(**extra: object) -> dict[str, Any]:
    state: dict[str, Any] = {
        "task_id": "task-1",
        "user_text": "как меня зовут?",
        "thread_id": "thread-1",
        # Классификация нужна снимку: без неё ``OrchestrationSnapshot`` fail-closed.
        "classification": IntentTaskResult(
            task_id="task-1",
            agent_role="intent_classifier",
            status="success",
            confidence=0.9,
            requires_review=False,
            output=IntentClassifierOutput(
                task_kind="knowledge_request",
                requires_mcp=False,
                candidate_capabilities=(),
                confidence=0.9,
                reasoning="Identity question about the user.",
            ),
        ),
    }
    state.update(extra)
    return state


def _facts() -> tuple[ProfileFact, ...]:
    return (
        ProfileFact(
            entry_key="profile:name",
            slot="user.preferred_name",
            text="Геннадий",
            value="Геннадий",
            user_id=_USER,
            origin="user_hitl",
            trust="verified",
            confidence=0.95,
        ),
    )


def _turn_state() -> TurnState:
    return TurnState(
        thread_id="thread-1",
        active_document_id=_DOC,
        resolved_attachments=(_DOC,),
        locale="ru-RU",
        policy_version="v1",
    )


def _recall_ctx(port: _ProfilePort | None) -> TurnRecallContext:
    return TurnRecallContext(
        memory_port=port,  # type: ignore[arg-type]  # fake реализует только читаемый путь
        thread_id="thread-1",
        query="как меня зовут?",
        user_id=_USER,
        org_id=None,
        limit=4,
        max_chars=800,
        min_confidence=0.7,
        scratchpad=None,
    )


def test_formatter_input_reads_profile_and_turn_state_from_the_graph() -> None:
    """Ни порт памяти, ни хранилище состояния не доступны форматеру: он получает данные."""
    state = _state(turn_state=_turn_state())
    snapshot = OrchestrationSnapshot.from_state(state)  # type: ignore[arg-type]

    task_input = build_formatter_input(snapshot, state, profile_facts=_facts())  # type: ignore[arg-type]

    assert task_input.profile_facts == _facts()
    assert task_input.turn_state is not None
    assert task_input.turn_state.active_document_id == _DOC


def test_formatter_parts_carry_both_blocks_end_to_end() -> None:
    state = _state(turn_state=_turn_state())
    snapshot = OrchestrationSnapshot.from_state(state)  # type: ignore[arg-type]
    task_input = build_formatter_input(snapshot, state, profile_facts=_facts())  # type: ignore[arg-type]

    parts = build_formatter_prompt_parts(task_input, system_identity="SYS", user_content="ASK")

    assert "Геннадий" in parts.known_facts_block
    assert str(_DOC) in parts.turn_state_block


def test_the_registered_address_form_reaches_the_writer_only_when_known() -> None:
    """C4/P3b: писатель видит регистр; ``unset`` → formal («вы»), не «ты» и не молчание."""
    state = _state(turn_state=_turn_state().with_address_formality("formal"))
    snapshot = OrchestrationSnapshot.from_state(state)  # type: ignore[arg-type]
    task_input = build_formatter_input(snapshot, state, profile_facts=_facts())  # type: ignore[arg-type]

    parts = build_formatter_prompt_parts(task_input, system_identity="SYS", user_content="ASK")
    assert "form: formal" in parts.address_formality_block

    unset_state = _state(turn_state=_turn_state())
    unset_snapshot = OrchestrationSnapshot.from_state(unset_state)  # type: ignore[arg-type]
    unset_input = build_formatter_input(unset_snapshot, unset_state, profile_facts=())  # type: ignore[arg-type]
    unset_parts = build_formatter_prompt_parts(unset_input, system_identity="SYS", user_content="ASK")
    assert "form: formal" in unset_parts.address_formality_block


@pytest.mark.asyncio()
async def test_the_turn_reads_the_profile_once_and_only_when_personalization_is_on() -> None:
    port = _ProfilePort()

    with turn_recall_context(_recall_ctx(port)):
        facts = await _formatter_profile_facts(_state())  # type: ignore[arg-type]

    assert port.get_calls == [(("user", _USER), profile_entry_key(slot)) for slot in PROFILE_SLOTS]
    assert [fact.value for fact in facts] == ["Геннадий"]

    # Второй вызов вне контекста хода: персонализация выключена → хранилище не трогаем.
    with turn_recall_context(_recall_ctx(port)):
        assert await _formatter_profile_facts(_state(use_memory=False)) == ()  # type: ignore[arg-type]
    assert len(port.get_calls) == len(PROFILE_SLOTS)


@pytest.mark.asyncio()
async def test_without_a_bound_turn_context_there_are_no_facts_and_no_guesses() -> None:
    """Тестовый/скриптовый вызов узла без порта памяти — пустой профиль, не выдумка."""
    assert await _formatter_profile_facts(_state()) == ()  # type: ignore[arg-type]
