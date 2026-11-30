# tests/unit/test_memory_keeper_evidence.py

"""S-06: extractor scope, verbatim evidence, PII refusal, and refusal ≠ success.

The extractor is the only writer of *inferred* memory, and its input is a transcript it
does not control. These tests pin the three server-side gates that no prompt can enforce:
a fact must quote a user turn, it may not leave the user/thread tiers, and it may not
carry structured PII. A failed LLM stage must also reach the queue as ``fail()``.
"""

from __future__ import annotations

import json

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.agents.memory_keeper import MEMORY_KEEPER_CONFIG, MemoryKeeperAgent
from palatium_ai.application.agents.memory_keeper.agent import LLM_STAGE_FAILURE
from palatium_ai.application.agents.memory_keeper.parsing import (
    FACT_DROP_QUOTE_NOT_IN_USER_TURN,
    FACT_DROP_SCOPE_NOT_ALLOWED,
    FACT_DROP_SENSITIVE_PII,
    filter_unsupported_facts,
    parse_memory_keeper_output,
)
from palatium_ai.application.orchestration.agent_bridge import memory_keeper_output_to_task_result
from palatium_ai.application.services.memory_extract import (
    MemoryExtractJob,
    MemoryExtractService,
    MemoryExtractStageError,
)
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.memory_keeper import MemoryFactCandidate, MemoryKeeperOutput
from palatium_ai.domain.agents.messages import AgentInput, AgentOutput
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from palatium_ai.infrastructure.memory.extract_job_queue import InMemoryExtractJobQueue
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort
from tests.conftest import FakeLLMPort

_EXCERPT = "user: Я предпочитаю таблицы для повестки встречи.\nassistant: Записал.\nuser: Спасибо."


def _fact(**overrides: object) -> MemoryFactCandidate:
    payload: dict[str, object] = {
        "text": "User prefers tables for meeting agendas",
        "kind": "preference",
        "scope": "user",
        "confidence": 0.9,
        "evidence_quote": "Я предпочитаю таблицы для повестки встречи",
        "key_hint": "pref-tables",
    }
    payload.update(overrides)
    return MemoryFactCandidate(**payload)  # type: ignore[arg-type]


def _kept(facts: tuple[MemoryFactCandidate, ...]) -> int:
    return len(filter_unsupported_facts(MemoryKeeperOutput(facts=facts), transcript_excerpt=_EXCERPT).facts)


def test_quote_from_a_user_turn_is_kept() -> None:
    assert _kept((_fact(),)) == 1


def test_hallucinated_quote_is_dropped_and_counted() -> None:
    before = agent_metrics.memory_extract_fact_dropped_count(FACT_DROP_QUOTE_NOT_IN_USER_TURN)

    kept = _kept((_fact(evidence_quote="Я предпочитаю графики"),))

    assert kept == 0
    assert agent_metrics.memory_extract_fact_dropped_count(FACT_DROP_QUOTE_NOT_IN_USER_TURN) == before + 1


def test_quote_only_in_an_assistant_turn_is_not_evidence() -> None:
    """The model may not launder its own paraphrase into a user fact."""
    assert _kept((_fact(evidence_quote="Записал."),)) == 0


def test_quote_shorter_than_the_floor_is_dropped() -> None:
    assert _kept((_fact(evidence_quote="Спасибо"),)) == 0


def test_org_scope_is_rejected_at_parse() -> None:
    before = agent_metrics.memory_extract_fact_dropped_count(FACT_DROP_SCOPE_NOT_ALLOWED)
    raw = json.dumps(
        {
            "facts": [
                {
                    "text": "Acme legal contact is Ivanova",
                    "kind": "fact",
                    "scope": "org",
                    "confidence": 0.9,
                    "evidence_quote": "Я предпочитаю таблицы для повестки встречи",
                    "source_role": "user",
                }
            ],
            "reasoning": "contact",
        }
    )

    output = parse_memory_keeper_output(raw)

    assert output.facts == ()
    assert agent_metrics.memory_extract_fact_dropped_count(FACT_DROP_SCOPE_NOT_ALLOWED) == before + 1


def test_sensitive_pii_fact_is_dropped() -> None:
    before = agent_metrics.memory_extract_fact_dropped_count(FACT_DROP_SENSITIVE_PII)
    fact = _fact(text="Почта пользователя ivan.petrov@example.com")

    assert _kept((fact,)) == 0
    assert agent_metrics.memory_extract_fact_dropped_count(FACT_DROP_SENSITIVE_PII) == before + 1


class _ExplodingLLMPort:
    async def generate(self, *_args: object, **_kwargs: object) -> object:
        raise RuntimeError("provider is down")


@pytest.mark.asyncio()
async def test_llm_stage_failure_is_a_failure_not_an_empty_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = MemoryKeeperAgent(Harness(llm=_ExplodingLLMPort()), MEMORY_KEEPER_CONFIG)  # type: ignore[arg-type]

    async def _boom(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("provider is down")

    monkeypatch.setattr(agent._harness, "call_llm", _boom)
    output = await agent.run(
        AgentInput(
            task_id=uuid4(),
            trace_id="extract-s06-failure",
            instruction="",
            context={
                "_task_id": "task-s06",
                "thread_id": "thread-s06",
                "transcript_excerpt": _EXCERPT,
                "existing_memory_texts_json": "[]",
            },
        )
    )

    assert output.status == "failure"
    assert output.confidence == 0.0
    assert output.error_message == LLM_STAGE_FAILURE
    mapped = memory_keeper_output_to_task_result(output, task_id="task-s06", agent_role="memory_keeper")
    assert mapped.status == "failure"


class _FailingHarness:
    """``execute_with_guardrails`` returns a failed extractor output, as the real harness does."""

    def __init__(self, agent: MemoryKeeperAgent) -> None:
        self._agent = agent
        self.agent = agent

    async def execute_with_guardrails(self, _agent: object, agent_input: AgentInput) -> AgentOutput:
        return AgentOutput(
            task_id=agent_input.task_id,
            status="failure",
            confidence=0.0,
            output=MemoryKeeperOutput(facts=(), reasoning="skipped"),
            error_message=LLM_STAGE_FAILURE,
        )


class _Dialog:
    async def list_recent_turns(self, *, thread_id: str, limit: int = 12) -> DialogTurnWindow:
        turn = DialogTurn(
            id=uuid4(),
            thread_id=thread_id,
            role="user",
            content="Я предпочитаю таблицы для повестки встречи.",
            seq=0,
            created_at=datetime.now(UTC),
        )
        return DialogTurnWindow(thread_id=thread_id, turns=(turn,), limit=limit)


@pytest.mark.asyncio()
async def test_failed_extraction_raises_so_the_queue_can_retry() -> None:
    queue = InMemoryExtractJobQueue()
    keeper = MemoryKeeperAgent(Harness(llm=FakeLLMPort("{}")), MEMORY_KEEPER_CONFIG)
    service = MemoryExtractService(
        harness=_FailingHarness(keeper),  # type: ignore[arg-type]
        memory_keeper=keeper,
        memory_port=InMemoryMemoryPort(),
        memory_persistence=object(),  # type: ignore[arg-type] — never reached on failure
        job_queue=queue,
        dialog_turn_store=_Dialog(),  # type: ignore[arg-type]
    )
    assert await queue.enqueue(thread_id="thread-s06", task_id="task-s06", user_id="user-s06") == "queued"
    record = await queue.claim()
    assert record is not None
    job = MemoryExtractJob(
        thread_id=record.thread_id,
        task_id=record.task_id,
        user_id="user-s06",
        job_id=record.id,
    )

    with pytest.raises(MemoryExtractStageError):
        await service._process_job(job)
