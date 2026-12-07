# tests/golden/test_identity_fast_path.py

"""I8 through the real turn: «как меня зовут?» answers from the profile, not the persona.

The contract test (``tests/contract/test_fast_path.py``) pins the decision in isolation.
This one runs the whole turn through ``IntentService`` on the real classifier with a
seeded memory port, because the regression the SPEC fixes was at this boundary: the
turn used to reach the formatter, and the formatter answered from the product persona
(«Меня зовут Palatium AI»). The assertions are therefore about which agents never run,
not only about the final string.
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

_USER = "user-identity"
_ORG = "org-identity"
_THREAD = "thread-identity"
_PROMPT = "Как меня зовут?"

_IDENTITY_JSON = json.dumps(
    {
        "task_kind": "identity_question",
        "requires_mcp": False,
        "candidate_capabilities": [],
        "grounding": "none",
        "identity_ask_axis": "user.preferred_name",
        "confidence": 0.93,
        "reasoning": "the user asks what the assistant knows about them",
    }
)


class _FakeSessionService:
    async def touch_session(self, **_kwargs: object) -> None:
        return None

    async def assert_thread_access(self, **_kwargs: object) -> None:
        return None

    async def get_session(self, **_kwargs: object) -> object:
        return None


def _formatter_json(title: str) -> str:
    return json.dumps(
        {
            "schema_version": 1,
            "locale": "ru-RU",
            "title": title,
            "blocks": [{"type": "paragraph", "text": title}],
            "actions": [],
            "meta": {"confidence": 0.95, "requires_review": False, "source_refs": []},
        }
    )


class _IdentityTurnStack:
    """The turn plus the two LLMs that a profile answer must never reach."""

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

    async def seed_profile(self, *, text: str, value: str, origin: str, trust: str) -> None:
        await self.port.put(
            namespace=user_namespace(_USER),
            # D4: the canonical key is the identity — the read asks for this key only.
            key=profile_entry_key("user.preferred_name"),
            value={
                "text": text,
                "value": value,
                "user_id": _USER,
                "origin": origin,
                "trust": trust,
                PROFILE_SLOT_KEY: "user.preferred_name",
            },
        )

    async def ask(self, text: str = _PROMPT) -> object:
        self._turns += 1
        result = await self.service.process(
            text=text,
            thread_id=_THREAD,
            task_id=f"task-identity-{self._turns}",
            user_id=_USER,
            org_id=_ORG,
        )
        # The answer path is the deterministic node: no researcher, no formatter, no card.
        assert self.researcher_llm.calls == []
        assert self.formatter_llm.calls == []
        assert not result.hitl_cards
        assert result.requires_review is False
        return result


def _build_stack() -> _IdentityTurnStack:
    """Graph with the real classifier + hitl stack; memory is seeded by each test."""
    _, _, port, hitl, _handler = make_memory_hitl_stack()
    harness, intent_agent = make_intent_stack(FakeLLMPort(_IDENTITY_JSON))
    unused_researcher = FakeLLMPort('{"summary": "must-not-run", "confidence": 0.1, "sources_used": []}')
    unused_formatter = FakeLLMPort(_formatter_json("must-not-run"))
    graph = build_agent_graph(
        GraphAgents(
            continuation_agent=make_continuation_agent(harness=harness),
            intent_agent=intent_agent,
            supervisor_agent=make_supervisor_agent(harness),
            weaving_agent=make_weaving_agent(harness=harness),
            researcher_agent=make_researcher_agent(unused_researcher, harness=harness),
            coder_agent=make_coder_agent(harness=harness),
            analyst_agent=make_analyst_agent(harness=harness),
            critic_agent=make_critic_agent(FakeLLMPort("must-not-run")),
            formatter_agent=make_formatter_agent(unused_formatter),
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
    return _IdentityTurnStack(
        service=service,
        port=port,  # type: ignore[arg-type]
        hitl=hitl,  # type: ignore[arg-type]
        researcher_llm=unused_researcher,
        formatter_llm=unused_formatter,
    )


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_verified_name_is_stated_without_any_llm_writer() -> None:
    stack = _build_stack()
    await stack.seed_profile(
        text="Имя: Анна",
        value="Анна",
        origin="user_approved",
        trust="verified",
    )

    result = await stack.ask()

    assert result.output is not None
    text = result.output.plain_text()
    assert text == "Вас зовут Анна."
    assert "Palatium" not in text


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_inferred_name_is_asked_back_not_asserted() -> None:
    """ADR 0008: an inferred fact may be confirmed, never stated as the user's name."""
    stack = _build_stack()
    await stack.seed_profile(
        text="Имя: Борис",
        value="Борис",
        origin="extract",
        trust="inferred",
    )

    result = await stack.ask()

    assert result.output is not None
    text = result.output.plain_text()
    assert "Борис" in text
    assert text != "Вас зовут Борис."
    assert text.rstrip().endswith("?"), "inferred name is «Вас зовут X?», never a period claim"
    assert text.startswith("Вас зовут")


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_empty_profile_asks_exactly_one_question() -> None:
    stack = _build_stack()

    result = await stack.ask()

    assert result.output is not None
    text = result.output.plain_text()
    assert text == "Как к вам обращаться?"
    assert "Palatium" not in text


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_the_same_identity_question_twice_is_answered_twice_not_blamed() -> None:
    """X3 precision: a stored fact asked twice is still the fact, not a malfunction.

    The fuse must report the assistant's own failure to advance, and a profile read has none:
    replacing the second true answer with «это сбой с моей стороны» would be a false
    admission about correct behaviour — and the user would lose the fact they asked for.
    """
    stack = _build_stack()
    await stack.seed_profile(
        text="Имя: Анна",
        value="Анна",
        origin="user_approved",
        trust="verified",
    )

    first = await stack.ask("как меня зовут?")
    second = await stack.ask("как меня зовут?")

    for result in (first, second):
        assert result.output is not None
        assert result.output.plain_text() == "Вас зовут Анна."
    assert "сбой" not in second.output.plain_text(), "a truthful repeat is not a fault report"


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_direct_fact_ask_is_still_answered_by_the_profile_path() -> None:
    """ADR 0020: the identity row remains a fast fact read for a direct ask only.

    «почему ты не по имени?» is no longer answered here — it is a question about our
    behaviour, not the stored fact, and goes through normal generation. The golden turn for
    that ask lives in ``tests/golden/test_addressing_behaviour.py``; this test pins that the
    fact read still runs model-free for the ask it owns.
    """
    stack = _build_stack()
    await stack.seed_profile(
        text="Имя: Геннадий",
        value="Геннадий",
        origin="user_approved",
        trust="verified",
    )

    result = await stack.ask("как меня зовут?")

    assert result.output is not None
    assert result.output.plain_text() == "Вас зовут Геннадий."
    assert "Обращаюсь по имени" not in result.output.plain_text()
