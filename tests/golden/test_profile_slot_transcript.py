# tests/golden/test_profile_slot_transcript.py

"""DoD transcript of the owner hypothesis (2026-11-21), through the real graph.

The defect was a loop with three turns, each individually plausible:

    «как меня зовут?» → «Как к вам обращаться?»   (empty profile, one question)
    «гена»            → «Здравствуйте! Чем помочь?» (reply read as a new social intent)
    «как меня зовут?» → «Как к вам обращаться?»   (still empty; ask again)

X1 stores the answer to our own question, so the middle turn confirms the fact and the last
turn states it. X3 then blocks a verbatim repeat for *stateless* rows only: a card or a
shipped line that re-renders unchanged is a turn that failed to advance. An authored answer
is exempt (2026-11-25): the text has already been streamed to the user, so replacing it with
an admission at finalize is a post-stream swap — the live «answer, then one-line template»
defect. The repeat is still measured in ``answer.repeat_check``. X4 keeps a greeted thread
from greeting again. Every assertion is about the user-visible text, not the route.
"""

from __future__ import annotations

import json

from typing import TYPE_CHECKING

import pytest

from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.agents.intent_classifier import INTENT_CLASSIFIER_CONFIG, IntentClassifierAgent
from palatium_ai.application.orchestration import writer
from palatium_ai.application.orchestration.agent_registry import GraphAgents
from palatium_ai.application.orchestration.graph import build_agent_graph
from palatium_ai.application.services.intent_service import IntentService
from palatium_ai.domain.memory.namespaces import user_namespace
from palatium_ai.domain.policies.continuity import EffectiveRoutingIntent
from tests.conftest import (
    FakeDialogTurnStore,
    FakeLLMPort,
    SequentialFakeLLMPort,
    make_analyst_agent,
    make_coder_agent,
    make_continuation_agent,
    make_critic_agent,
    make_formatter_agent,
    make_graph_checkpointer,
    make_memory_hitl_stack,
    make_researcher_agent,
    make_supervisor_agent,
    make_weaving_agent,
)

if TYPE_CHECKING:
    from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort

_USER = "user-slot"
_ORG = "org-slot"

_SOCIAL = json.dumps(
    {
        "task_kind": "social_conversation",
        "requires_mcp": False,
        "candidate_capabilities": [],
        "grounding": "none",
        "confidence": 0.95,
        "reasoning": "phatic turn",
    }
)
_IDENTITY = json.dumps(
    {
        "task_kind": "identity_question",
        "requires_mcp": False,
        "candidate_capabilities": [],
        "grounding": "none",
        "identity_ask_axis": "user.preferred_name",
        "confidence": 0.93,
        "reasoning": "question about the user",
    }
)
_CRITIC = '{"accuracy_score": 9, "safety_score": 9, "requires_review": false, "summary": "ok"}'


def _formatter_json(text: str) -> str:
    return json.dumps(
        {
            "schema_version": 1,
            "locale": "ru-RU",
            "title": None,
            "blocks": [{"type": "paragraph", "text": text}],
            "actions": [],
            "meta": {"confidence": 0.5, "requires_review": False, "source_refs": []},
        }
    )


class _FakeSessionService:
    async def touch_session(self, **_kwargs: object) -> None:
        return None

    async def assert_thread_access(self, **_kwargs: object) -> None:
        return None

    async def get_session(self, **_kwargs: object) -> object:
        return None


class _TurnStack:
    def __init__(self, *, service: IntentService, port: InMemoryMemoryPort) -> None:
        self.service = service
        self.port = port
        self._task = 0

    async def ask(self, text: str, *, thread_id: str) -> str:
        self._task += 1
        result = await self.service.process(
            text=text,
            thread_id=thread_id,
            task_id=f"task-{self._task}",
            user_id=_USER,
            org_id=_ORG,
        )
        assert result.output is not None, "every turn of this transcript owes a document"
        return result.output.plain_text()

    async def slot_entry(self) -> dict[str, object] | None:
        return await self.port.get(namespace=user_namespace(_USER), key="profile:user.preferred_name")


def _build_stack(classifier_responses: list[str], *, formatter_text: str = "must-not-run") -> _TurnStack:
    """Real graph; only the classifier is scripted (one response per turn)."""
    intent_harness = Harness(llm=SequentialFakeLLMPort(classifier_responses))
    intent_agent = IntentClassifierAgent(intent_harness, INTENT_CLASSIFIER_CONFIG)
    graph_harness = Harness(llm=FakeLLMPort("{}"))
    graph = build_agent_graph(
        GraphAgents(
            continuation_agent=make_continuation_agent(harness=graph_harness),
            intent_agent=intent_agent,
            supervisor_agent=make_supervisor_agent(graph_harness),
            weaving_agent=make_weaving_agent(harness=graph_harness),
            researcher_agent=make_researcher_agent(
                FakeLLMPort('{"summary": "no", "confidence": 0.1, "sources_used": []}'), harness=graph_harness
            ),
            coder_agent=make_coder_agent(harness=graph_harness),
            analyst_agent=make_analyst_agent(harness=graph_harness),
            critic_agent=make_critic_agent(FakeLLMPort(_CRITIC)),
            formatter_agent=make_formatter_agent(FakeLLMPort(_formatter_json(formatter_text))),
        ),
        harness=graph_harness,
        checkpointer=make_graph_checkpointer(),
    )
    _save, _forget, port, hitl, _handler = make_memory_hitl_stack()
    service = IntentService(
        graph,  # type: ignore[arg-type]
        session_service=_FakeSessionService(),  # type: ignore[arg-type]
        hitl_service=hitl,  # type: ignore[arg-type]
        memory_port=port,  # type: ignore[arg-type]
        dialog_turn_store=FakeDialogTurnStore(),  # type: ignore[arg-type]
    )
    return _TurnStack(service=service, port=port)  # type: ignore[arg-type]


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_slot_answer_is_stored_and_never_asked_again() -> None:
    """DoD: «как меня зовут?» → «гена» → «как меня зовут?» ⇒ «Гена»."""
    stack = _build_stack([_IDENTITY, _SOCIAL, _IDENTITY])
    thread = "thread-slot-dod"

    first = await stack.ask("как меня зовут?", thread_id=thread)
    assert first == "Как к вам обращаться?"

    second = await stack.ask("гена", thread_id=thread)
    assert second == "Вас зовут Гена.", "the answer to our own question is a confirmation"
    assert "Как к вам обращаться" not in second

    entry = await stack.slot_entry()
    assert entry is not None, "the slot value must reach the profile store"
    assert entry.get("value") == "гена", "storage keeps the user's wording"
    assert entry.get("trust") == "verified"

    third = await stack.ask("как меня зовут?", thread_id=thread)
    assert third == "Вас зовут Гена."
    assert "Как к вам обращаться" not in third, "0 repeats: the profile is no longer empty"


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_repeated_stored_fact_is_answered_again_not_blamed() -> None:
    """A stored-fact row is exempt from the fuse: the same fact twice is the truth.

    The old contract replaced every third verbatim answer with «это сбой с моей стороны».
    For a composed answer that is right (the model failed to advance). For a row that only
    reads stored state it is a false admission: the user asked the same fact five times and
    nothing broke. The answer stays truthful and the repeat is still measured in
    ``answer.repeat_check`` (``same_ask_repeats``), so the dashboard sees it.

    The restated-name *wording* is no longer ours (ADR 0020: a live social turn is
    composed); its deterministic rendering is pinned at the exhaustion seam in
    ``tests/unit/test_phatic_state.py``. This transcript keeps the guarantee that belongs
    to the fact read: repetition never becomes a malfunction.
    """
    stack = _build_stack([_IDENTITY] * 6)
    thread = "thread-slot-repeat"

    answers = [await stack.ask("как меня зовут?", thread_id=thread) for _ in range(5)]

    assert answers[0] == "Как к вам обращаться?", "the empty profile asks once"
    assert all(answer == "Как к вам обращаться?" for answer in answers), "the question is stable"
    assert not any("сбой" in answer for answer in answers), "a truthful repeat is not a fault report"


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_social_turn_is_composed_by_the_writer_not_the_state_machine() -> None:
    """ADR 0020: the greeting is language, so the model writes it from context.

    The state machine no longer answers a live social turn: the Formatter receives the
    dialog, `KNOWN FACTS` and `ADDRESS FORMALITY`, and its utterance is what the user sees.
    A verbatim repeat of an *authored* answer is delivered again, not swapped for an
    admission: the text was already streamed, so a post-hoc replacement is the live
    «answer, then one-line template» defect (2026-11-25). The repeat is still measured.
    """
    utterance = "Привет, Гена! Чем займёмся?"
    stack = _build_stack([_SOCIAL, _SOCIAL], formatter_text=utterance)
    thread = "thread-phatic-repeat"

    first = await stack.ask("привет", thread_id=thread)
    second = await stack.ask("привет", thread_id=thread)

    assert first == utterance, "the writer's answer is delivered, not a canned line"
    assert "Могу помочь" not in first, "small talk is not a capability ask"
    assert second == utterance, "the answer that streamed is not replaced at finalize"
    assert "сбой" not in second, "a real repeat is not a fault report"


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_greeted_thread_is_not_greeted_again_when_the_budget_runs_out() -> None:
    """X4 survives where the template still answers: the exhausted turn.

    A live turn is composed, but a turn with no calls left still owes the deterministic
    greeting — exhausted social no longer paints a continuation line (alive 2026-12-01).
    """
    stack = _build_stack([_SOCIAL, _SOCIAL])
    thread = "thread-slot-greeted"

    first = await stack.ask("привет", thread_id=thread)
    assert first == "must-not-run", "the composed path answered the first turn"

    state = {
        "task_id": "task-exhausted",
        "thread_id": thread,
        "user_text": "мы уже здоровались",
        "response_locale": "ru-RU",
        "routing_intent": EffectiveRoutingIntent(
            task_kind="social_conversation",
            requires_mcp=False,
            grounding="none",
            reasoning="phatic turn",
        ),
        "budget_exhausted": "calls",
    }
    rendered = writer.render_budget_exhausted(state)  # type: ignore[arg-type]

    assert rendered is not None
    assert rendered.output is not None
    text = rendered.output.plain_text()
    assert "лимит" in text.lower(), "exhausted social exits honestly (ADR 0020)"
    assert "Я на связи." not in text
    assert "Здравствуйте" not in text
    assert "Могу помочь" not in text, "small talk is not a capability ask"
