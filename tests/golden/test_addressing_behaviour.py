# tests/golden/test_addressing_behaviour.py

"""ADR 0020 through the real turn: a question about our behaviour is language, not a fact.

The live defect 2026-11-23: «почему ты не обращаешься ко мне по имени?» was labelled
``identity_question`` and answered by the stored-fact renderer — «Тебя зовут Геннадий.»,
which restates the fact and answers nothing. The predicate that papered over it is
deleted; this turn goes to the writer, which has `KNOWN FACTS` and `ADDRESS FORMALITY` in
context and composes the utterance.

The test asserts the *path*, because the wording belongs to the model and is measured by
the live eval (``tests/eval/test_voice_addressing_live.py``) and the liveness judge
(Slice 6). What must never come back is the deterministic fact read on this ask.
"""

from __future__ import annotations

import json

from typing import TYPE_CHECKING

import pytest

from palatium_ai.application.orchestration.agent_registry import GraphAgents
from palatium_ai.application.orchestration.graph import build_agent_graph
from palatium_ai.application.services.intent_service import IntentService
from palatium_ai.domain.memory.namespaces import user_namespace
from palatium_ai.domain.memory.profile_facts import PROFILE_SLOT_KEY, profile_entry_key
from tests.conftest import (
    FakeDialogTurnStore,
    FakeLLMPort,
    make_analyst_agent,
    make_coder_agent,
    make_continuation_agent,
    make_critic_agent,
    make_formatter_agent,
    make_graph_checkpointer,
    make_intent_stack,
    make_memory_hitl_stack,
    make_researcher_agent,
    make_supervisor_agent,
    make_weaving_agent,
)

if TYPE_CHECKING:
    from palatium_ai.application.services.hitl_service import HitlService
    from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort

_USER = "user-behaviour"
_ORG = "org-behaviour"
_THREAD = "thread-behaviour"
_ASK = "почему ты не обращаешься ко мне по имени?"
#: The composed answer is deliberately not the stored fact, so the path is observable.
_UTTERANCE = "Обращаюсь по имени, когда оно подтверждено, Геннадий. Что разберём?"
_FACT_ANSWER = "Тебя зовут Геннадий."

_SOCIAL_JSON = json.dumps(
    {
        "task_kind": "social_conversation",
        "requires_mcp": False,
        "candidate_capabilities": [],
        "grounding": "none",
        "grounding_reason": "behaviour question",
        "confidence": 0.9,
        "reasoning": "a question about the assistant's own behaviour, not the stored fact",
    }
)


class _FakeSessionService:
    async def touch_session(self, **_kwargs: object) -> None:
        return None

    async def assert_thread_access(self, **_kwargs: object) -> None:
        return None

    async def get_session(self, **_kwargs: object) -> object:
        return None


def _formatter_json(text: str) -> str:
    return json.dumps(
        {
            "schema_version": 1,
            "locale": "ru-RU",
            "title": None,
            "blocks": [{"type": "paragraph", "text": text}],
            "actions": [],
            "meta": {"confidence": 0.95, "requires_review": False, "source_refs": []},
        }
    )


class _BehaviourTurnStack:
    def __init__(
        self,
        *,
        service: IntentService,
        port: InMemoryMemoryPort,
        hitl: HitlService,
        researcher_llm: FakeLLMPort,
        formatter_llm: FakeLLMPort,
    ) -> None:
        self.service = service
        self.port = port
        self.hitl = hitl
        self.researcher_llm = researcher_llm
        self.formatter_llm = formatter_llm
        self._turns = 0

    async def seed_name(self, name: str) -> None:
        await self.port.put(
            namespace=user_namespace(_USER),
            key=profile_entry_key("user.preferred_name"),
            value={
                "text": f"Имя: {name}",
                "value": name,
                "user_id": _USER,
                "origin": "user_approved",
                "trust": "verified",
                PROFILE_SLOT_KEY: "user.preferred_name",
            },
        )

    async def ask(self) -> object:
        self._turns += 1
        return await self.service.process(
            text=_ASK,
            thread_id=_THREAD,
            task_id=f"task-behaviour-{self._turns}",
            user_id=_USER,
            org_id=_ORG,
        )


def _build_stack() -> _BehaviourTurnStack:
    _, _, port, hitl, _handler = make_memory_hitl_stack()
    harness, intent_agent = make_intent_stack(FakeLLMPort(_SOCIAL_JSON))
    unused_researcher = FakeLLMPort('{"summary": "must-not-run", "confidence": 0.1, "sources_used": []}')
    formatter_llm = FakeLLMPort(_formatter_json(_UTTERANCE))
    graph = build_agent_graph(
        GraphAgents(
            continuation_agent=make_continuation_agent(harness=harness),
            intent_agent=intent_agent,
            supervisor_agent=make_supervisor_agent(harness),
            weaving_agent=make_weaving_agent(harness=harness),
            researcher_agent=make_researcher_agent(unused_researcher, harness=harness),
            coder_agent=make_coder_agent(harness=harness),
            analyst_agent=make_analyst_agent(harness=harness),
            critic_agent=make_critic_agent(
                FakeLLMPort('{"accuracy_score": 9, "safety_score": 9, "requires_review": false, "summary": "ok"}')
            ),
            formatter_agent=make_formatter_agent(formatter_llm),
        ),
        harness=harness,
        checkpointer=make_graph_checkpointer(),
    )
    service = IntentService(
        graph,  # type: ignore[arg-type]
        session_service=_FakeSessionService(),  # type: ignore[arg-type]
        hitl_service=hitl,  # type: ignore[arg-type]
        memory_port=port,  # type: ignore[arg-type]
        dialog_turn_store=FakeDialogTurnStore(),  # type: ignore[arg-type]
    )
    return _BehaviourTurnStack(
        service=service,
        port=port,  # type: ignore[arg-type]
        hitl=hitl,
        researcher_llm=unused_researcher,
        formatter_llm=formatter_llm,
    )


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_behaviour_ask_is_composed_not_answered_with_the_fact() -> None:
    stack = _build_stack()
    await stack.seed_name("Геннадий")

    result = await stack.ask()

    assert result.output is not None
    text = result.output.plain_text()
    assert stack.formatter_llm.calls, "the writer must compose the behaviour answer (ADR 0020)"
    assert stack.researcher_llm.calls == [], "the ask needs no external work"
    assert text == _UTTERANCE
    assert _FACT_ANSWER not in text, "the stored fact is the non-answer this path removes"
