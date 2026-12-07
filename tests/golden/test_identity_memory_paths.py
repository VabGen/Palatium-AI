# tests/golden/test_identity_memory_paths.py

"""Alive identity/memory paths: explicit slot card vs living recall (no «имя или место»).

Contract (owner 2026-12-02):
* ``identity_reply`` only for an explicit ProfileSlot + high confidence;
* addressing / «что ты знаешь» → living path with verified facts only;
* empty memory overview → honest empty, no invention;
* inferred and system locale/org never enter the writer packet.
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

_USER = "user-mem-paths"
_ORG = "org-mem-paths"
_THREAD = "thread-mem-paths"
#: Retired canned menu — must never ship again (alive 2026-12-02).
_BANNED_AXIS_MENU = (
    "Уточни, пожалуйста: имя или место — о чём спросить память?",
    "Please clarify: name or location — which stored fact should I answer?",
)

_NAME_SLOT_JSON = json.dumps(
    {
        "task_kind": "identity_question",
        "requires_mcp": False,
        "candidate_capabilities": [],
        "grounding": "none",
        "identity_ask_axis": "user.preferred_name",
        "confidence": 0.93,
        "reasoning": "direct name ask",
    }
)
_LOCATION_SLOT_JSON = json.dumps(
    {
        "task_kind": "identity_question",
        "requires_mcp": False,
        "candidate_capabilities": [],
        "grounding": "none",
        "identity_ask_axis": "user.location",
        "confidence": 0.93,
        "reasoning": "direct location ask",
    }
)
_BROAD_IDENTITY_JSON = json.dumps(
    {
        "task_kind": "identity_question",
        "requires_mcp": False,
        "candidate_capabilities": [],
        "grounding": "none",
        "identity_ask_axis": "none",
        "confidence": 0.9,
        "reasoning": "broad what-do-you-know",
    }
)
_ADDRESSING_SOCIAL_JSON = json.dumps(
    {
        "task_kind": "social_conversation",
        "requires_mcp": False,
        "candidate_capabilities": [],
        "grounding": "none",
        "identity_ask_axis": "none",
        "confidence": 0.92,
        "reasoning": "addressing behaviour",
    }
)
_LOW_CONF_NAME_JSON = json.dumps(
    {
        "task_kind": "identity_question",
        "requires_mcp": False,
        "candidate_capabilities": [],
        "grounding": "none",
        "identity_ask_axis": "user.preferred_name",
        "confidence": 0.4,
        "reasoning": "guessed name slot",
    }
)


def _formatter_json(text: str) -> str:
    return json.dumps(
        {
            "schema_version": 1,
            "locale": "ru-RU",
            "title": None,
            "blocks": [{"type": "paragraph", "text": text}],
            "actions": [],
            "meta": {"confidence": 0.9, "requires_review": False, "source_refs": []},
        }
    )


class _FakeSessionService:
    async def touch_session(self, **_kwargs: object) -> None:
        return None

    async def assert_thread_access(self, **_kwargs: object) -> None:
        return None

    async def get_session(self, **_kwargs: object) -> object:
        return None


class _Stack:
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

    async def seed_slot(
        self,
        *,
        slot: str,
        value: str,
        origin: str = "user_hitl",
        trust: str = "verified",
        contains_pii: bool = False,
    ) -> None:
        await self.port.put(
            namespace=user_namespace(_USER),
            key=profile_entry_key(slot),  # type: ignore[arg-type]
            value={
                "text": f"{slot}: {value}",
                "value": value,
                "user_id": _USER,
                "origin": origin,
                "trust": trust,
                "contains_pii": contains_pii,
                PROFILE_SLOT_KEY: slot,
            },
        )

    async def ask(self, text: str, *, org_id: str | None = _ORG) -> object:
        self._turns += 1
        return await self.service.process(
            text=text,
            thread_id=_THREAD,
            task_id=f"task-mem-{self._turns}",
            user_id=_USER,
            org_id=org_id or "",
        )


def _build(intent_json: str, *, formatter_text: str = "живой ответ") -> _Stack:
    _, _, port, hitl, _handler = make_memory_hitl_stack()
    harness, intent_agent = make_intent_stack(FakeLLMPort(intent_json))
    researcher = FakeLLMPort('{"summary": "must-not-matter", "confidence": 0.1, "sources_used": []}')
    formatter = FakeLLMPort(_formatter_json(formatter_text))
    graph = build_agent_graph(
        GraphAgents(
            continuation_agent=make_continuation_agent(harness=harness),
            intent_agent=intent_agent,
            supervisor_agent=make_supervisor_agent(harness),
            weaving_agent=make_weaving_agent(harness=harness),
            researcher_agent=make_researcher_agent(researcher, harness=harness),
            coder_agent=make_coder_agent(harness=harness),
            analyst_agent=make_analyst_agent(harness=harness),
            critic_agent=make_critic_agent(FakeLLMPort("must-not-run")),
            formatter_agent=make_formatter_agent(formatter),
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
    return _Stack(
        service=service,
        port=port,  # type: ignore[arg-type]
        hitl=hitl,  # type: ignore[arg-type]
        researcher_llm=researcher,
        formatter_llm=formatter,
    )


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_explicit_name_slot_is_identity_card() -> None:
    stack = _build(_NAME_SLOT_JSON)
    await stack.seed_slot(slot="user.preferred_name", value="Анна")
    result = await stack.ask("как меня зовут?")
    assert result.output is not None
    text = result.output.plain_text()
    assert text == "Вас зовут Анна."
    assert stack.formatter_llm.calls == []
    for banned in _BANNED_AXIS_MENU:
        assert banned not in text


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_explicit_location_slot_is_identity_card() -> None:
    stack = _build(_LOCATION_SLOT_JSON)
    await stack.seed_slot(slot="user.location", value="Минск")
    result = await stack.ask("где я живу?")
    assert result.output is not None
    text = result.output.plain_text()
    assert "Минск" in text
    assert "Анна" not in text
    assert "обращаться" not in text.casefold()
    assert stack.formatter_llm.calls == []


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_addressing_is_living_path_not_slot_menu() -> None:
    stack = _build(_ADDRESSING_SOCIAL_JSON, formatter_text="Буду обращаться по имени, когда оно подтверждено.")
    await stack.seed_slot(slot="user.preferred_name", value="Геннадий")
    result = await stack.ask("как ты должен обращаться ко мне")
    assert result.output is not None
    text = result.output.plain_text()
    for banned in _BANNED_AXIS_MENU:
        assert banned not in text
    assert text != "Вас зовут Геннадий."
    assert stack.formatter_llm.calls, "addressing must reach the living writer"


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_what_do_you_know_empty_is_honest_without_invention() -> None:
    # No session org → memory_overview path (SED org demotes to edms /me living writer).
    stack = _build(_BROAD_IDENTITY_JSON, formatter_text="Тебя зовут Выдуманный и ты живёшь на Марсе.")
    result = await stack.ask("что ты обо мне знаешь?", org_id="")
    assert result.output is not None
    text = result.output.plain_text()
    assert "Выдуманный" not in text
    assert "Марсе" not in text
    for banned in _BANNED_AXIS_MENU:
        assert banned not in text
    assert "не знаю" in text.casefold() or "ничего" in text.casefold()


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_what_do_you_know_with_verified_facts_is_living_not_menu() -> None:
    stack = _build(_BROAD_IDENTITY_JSON, formatter_text="О тебе знаю: тебя зовут Анна, город Минск.")
    await stack.seed_slot(slot="user.preferred_name", value="Анна")
    await stack.seed_slot(slot="user.location", value="Минск")
    result = await stack.ask("что ты обо мне знаешь?")
    assert result.output is not None
    text = result.output.plain_text()
    for banned in _BANNED_AXIS_MENU:
        assert banned not in text
    assert stack.formatter_llm.calls, "non-empty overview uses the living writer"
    assert "Анна" in text or "Минск" in text


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_low_confidence_slot_does_not_take_identity_card() -> None:
    stack = _build(_LOW_CONF_NAME_JSON, formatter_text="Уточни, пожалуйста, о каком факте речь?")
    await stack.seed_slot(slot="user.preferred_name", value="Анна")
    result = await stack.ask("как меня зовут?")
    assert result.output is not None
    text = result.output.plain_text()
    assert text != "Вас зовут Анна."
    for banned in _BANNED_AXIS_MENU:
        assert banned not in text
    assert stack.formatter_llm.calls, "low-confidence slot ask is living, not memory_lookup"


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_inferred_name_never_enters_what_do_you_know() -> None:
    stack = _build(_BROAD_IDENTITY_JSON, formatter_text="О тебе знаю только подтверждённое.")
    await stack.seed_slot(
        slot="user.preferred_name",
        value="Борис",
        origin="extract",
        trust="inferred",
    )
    result = await stack.ask("что ты обо мне знаешь?")
    assert result.output is not None
    text = result.output.plain_text()
    assert "Борис" not in text
    for banned in _BANNED_AXIS_MENU:
        assert banned not in text


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_system_org_locale_not_presented_as_user_facts() -> None:
    stack = _build(_BROAD_IDENTITY_JSON, formatter_text="О тебе: Анна.")
    await stack.seed_slot(slot="user.preferred_name", value="Анна")
    await stack.seed_slot(slot="user.locale", value="ru-RU", origin="system", trust="verified")
    await stack.seed_slot(slot="user.org", value="AcmeCorp", origin="system", trust="verified")
    result = await stack.ask("что ты обо мне знаешь?")
    assert result.output is not None
    text = result.output.plain_text()
    assert "AcmeCorp" not in text
    assert "ru-RU" not in text


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_legacy_checkpoint_axis_name_maps_to_preferred_name() -> None:
    """Old checkpoints/logs with axis=name|location still resolve to ProfileSlot cards."""
    from palatium_ai.domain.policies.identity_ask import IdentityAskPolicy

    assert IdentityAskPolicy.normalize("name") == "user.preferred_name"
    assert IdentityAskPolicy.normalize("location") == "user.location"
    assert IdentityAskPolicy.normalize("name_and_location") == "none"
    stack = _build(
        json.dumps(
            {
                "task_kind": "identity_question",
                "requires_mcp": False,
                "candidate_capabilities": [],
                "grounding": "none",
                "identity_ask_axis": "name",
                "confidence": 0.93,
                "reasoning": "legacy checkpoint axis",
            }
        )
    )
    await stack.seed_slot(slot="user.preferred_name", value="Анна")
    result = await stack.ask("как меня зовут?")
    assert result.output is not None
    assert result.output.plain_text() == "Вас зовут Анна."
