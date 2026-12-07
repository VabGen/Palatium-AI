# tests/golden/test_bare_name_confirm.py

"""Bare name after an addressing invite: «Вас зовут X?» then verified only on confirm."""

from __future__ import annotations

import json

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

_USER = "user-bare-name"
_ORG = "org-bare-name"
_THREAD = "thread-bare-name"
_SOCIAL_JSON = json.dumps(
    {
        "task_kind": "social_conversation",
        "requires_mcp": False,
        "candidate_capabilities": [],
        "grounding": "none",
        "confidence": 0.9,
        "reasoning": "bare name offer",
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


def _entry_payload(entry: object) -> dict[str, object]:
    if isinstance(entry, dict):
        return entry
    value = getattr(entry, "value", entry)
    assert isinstance(value, dict)
    return value


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_bare_name_asks_confirm_then_verifies_on_ack() -> None:
    _, _, port, hitl, _handler = make_memory_hitl_stack()
    dialog = FakeDialogTurnStore()
    await dialog.append_turn(
        thread_id=_THREAD,
        role="user",
        content="как ты должен ко мне обращаться?",
    )
    await dialog.append_turn(
        thread_id=_THREAD,
        role="assistant",
        content="Я пока не знаю, как к тебе обращаться. Как тебя зовут?",
    )

    harness, intent_agent = make_intent_stack(FakeLLMPort(_SOCIAL_JSON))
    formatter = FakeLLMPort(_formatter_json("must-not-matter"))
    graph = build_agent_graph(
        GraphAgents(
            continuation_agent=make_continuation_agent(harness=harness),
            intent_agent=intent_agent,
            supervisor_agent=make_supervisor_agent(harness),
            weaving_agent=make_weaving_agent(harness=harness),
            researcher_agent=make_researcher_agent(FakeLLMPort("{}"), harness=harness),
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
        dialog_turn_store=dialog,  # type: ignore[arg-type]
    )

    first = await service.process(
        text="геннадий",
        thread_id=_THREAD,
        task_id="task-bare-1",
        user_id=_USER,
        org_id=_ORG,
    )
    assert first.output is not None
    ask = first.output.plain_text()
    assert ask.endswith("?")
    assert "геннадий" in ask.casefold()
    assert ask.startswith("Вас зовут")
    entry = await port.get(namespace=user_namespace(_USER), key=profile_entry_key("user.preferred_name"))
    assert entry is not None
    payload = _entry_payload(entry)
    assert payload.get("trust") == "inferred"
    assert payload.get(PROFILE_SLOT_KEY) == "user.preferred_name"

    second = await service.process(
        text="да",
        thread_id=_THREAD,
        task_id="task-bare-2",
        user_id=_USER,
        org_id=_ORG,
    )
    assert second.output is not None
    confirmed = second.output.plain_text()
    assert confirmed == "Вас зовут Геннадий."
    entry2 = await port.get(namespace=user_namespace(_USER), key=profile_entry_key("user.preferred_name"))
    assert entry2 is not None
    payload2 = _entry_payload(entry2)
    assert payload2.get("trust") == "verified"
