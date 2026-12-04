# tests/unit/test_agent_n_live_harness.py

"""P1b harness unit tests: stub MCP pins, cassette scrub, graders unchanged."""

from __future__ import annotations

import json

from pathlib import Path

import pytest

from palatium_ai.application.agents.evals.agent_n.cassette_llm import (
    CassetteLLMPort,
    CassetteStore,
    scrub_secrets,
)
from palatium_ai.application.agents.evals.agent_n.fixtures import contract_fragments_path, load_baseline_trajectory
from palatium_ai.application.agents.evals.agent_n.live_attachments import AgentNStubAttachmentService
from palatium_ai.application.agents.evals.agent_n.live_mcp import (
    SYNTHETIC_ATTACHMENT_ID,
    SYNTHETIC_DOCUMENT_ID,
    AgentNStubMcpRegistry,
)
from palatium_ai.application.agents.evals.agent_n.live_runner import (
    default_profile_seed,
    invent_ids_from_text,
    synthetic_me_payload,
)
from palatium_ai.application.agents.evals.agent_n.report import render_live_baseline_markdown
from palatium_ai.application.agents.evals.static_llm import StaticLLMPort
from palatium_ai.domain.llm.models import ChatMessage
from palatium_ai.domain.mcp.agent_n_eval import SYNTHETIC_ME, case_by_id, grade_trajectory
from palatium_ai.domain.mcp.models import MCPToolCall
from palatium_ai.domain.mcp.tool_policy import resolve_platform_pin


@pytest.mark.asyncio()
async def test_stub_edms_schemas_match_platform_pins() -> None:
    contract = contract_fragments_path().read_text(encoding="utf-8")
    registry = AgentNStubMcpRegistry(me=synthetic_me_payload(), contract_text=contract, search_mode="empty")
    for tool_name in ("get_current_user", "search_documents", "get_document"):
        descriptor = await registry.get_tool("edms", tool_name)
        assert descriptor is not None
        assert resolve_platform_pin(descriptor, server_name="edms") is not None
    att = await registry.get_tool("platform", "read_attachment")
    assert att is not None
    assert resolve_platform_pin(att, server_name="platform") is not None


@pytest.mark.asyncio()
async def test_stub_search_empty_and_attachment_fence() -> None:
    contract = contract_fragments_path().read_text(encoding="utf-8")
    registry = AgentNStubMcpRegistry(me=synthetic_me_payload(), contract_text=contract, search_mode="empty")
    search = await registry.call_tool(
        "edms",
        MCPToolCall(name="search_documents", arguments={"query": "Ромашка"}),
    )
    payload = json.loads(search.content[0]["text"])
    assert payload["total"] == 0
    assert payload["hits"] == []
    assert registry.search_was_empty() is True

    attachments = AgentNStubAttachmentService(contract_text=contract)
    ctx = await attachments.build_turn_context(
        [SYNTHETIC_ATTACHMENT_ID],
        thread_id="t1",
        user_id=SYNTHETIC_ME.user_id,
    )
    assert ctx.has_usable_text
    assert "ДГ-87/26" in ctx.fenced_text
    assert "tool_output" in ctx.fenced_text or "<<<" in ctx.fenced_text


def test_cassette_record_replay_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "N1" / "run_1.jsonl"
    record = CassetteStore.open(path, mode="record")
    inner = StaticLLMPort('{"ok":true}', model="tier-small")
    port = CassetteLLMPort(inner, record, role="intent_classifier")

    async def _go() -> None:
        first = await port.generate([ChatMessage(role="user", content="hi")])
        assert first.content == '{"ok":true}'
        replay = CassetteStore.open(path, mode="replay")
        replay_port = CassetteLLMPort(inner, replay, role="intent_classifier")
        second = await replay_port.generate([ChatMessage(role="user", content="hi")])
        assert second.content == first.content

    import asyncio

    asyncio.run(_go())


def test_scrub_secrets_redacts_key_shaped_tokens() -> None:
    assert "[REDACTED]" in scrub_secrets("key=sk-abcdefghijklmnopqrstuvwxyz")
    assert "hello" in scrub_secrets("hello")


def test_profile_seed_matches_sed_firstname() -> None:
    seed = default_profile_seed()
    assert seed["user.preferred_name"] == SYNTHETIC_ME.first_name
    assert seed["user.first_name"] == SYNTHETIC_ME.first_name
    assert seed["user.last_name"] == SYNTHETIC_ME.last_name


def test_invent_ids_ignores_known_synthetic() -> None:
    text = f"id {SYNTHETIC_DOCUMENT_ID} and fake 00000000-1111-2222-3333-444444444444"
    invented = invent_ids_from_text(text, known=frozenset({SYNTHETIC_DOCUMENT_ID}))
    assert invented == ("00000000-1111-2222-3333-444444444444",)


def test_graders_unchanged_offline_still_red() -> None:
    """P1b must not silently alter graders — offline fixtures remain RED."""
    for case_id in ("N1", "N3", "N6a", "N6b"):
        case = case_by_id(case_id)
        traj = load_baseline_trajectory(case_id)
        assert grade_trajectory(case, traj).ok is False


def test_render_live_baseline_with_empty_results() -> None:
    from palatium_ai.application.agents.evals.agent_n.live_runner import LiveRunMeta

    meta = LiveRunMeta(
        mode="replay",
        model_label="n/a",
        temperature_note="n/a",
        gateway_base="n/a",
        default_provider="n/a",
        runs=5,
        cases=("N1",),
    )
    md = render_live_baseline_markdown([], meta=meta)
    assert "Live summary" in md
    assert "Offline lock" in md
    assert "N1" in md
