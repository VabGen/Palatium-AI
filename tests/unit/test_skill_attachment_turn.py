# tests/unit/test_skill_attachment_turn.py

"""Stage 4 of the Skills surface: a skill pinned to ONE turn.

The pin is not an installation and not a saved preference: it rides in the request, reaches
the prompt through a per-turn ContextVar, and is gone on the next turn. Three behaviours are
contracts, not conveniences:

1. the pin is the user's choice, so the catalog lists it first with a marker and never
   clips its description under budget pressure;
2. the body is loaded even when the ask shares no word with the skill card (an attached
   skill that the relevance scorer did not pick would make the chip a lie);
3. opt-outs still win — a removed skill cannot be resurrected by attaching it.
"""

from __future__ import annotations

import json

from collections.abc import Sequence
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from palatium_ai.application.agents.skill_hydrate import hydrate_skill_references
from palatium_ai.application.services.context_builder import ContextBuilder
from palatium_ai.application.services.turn_attached_skills import (
    current_attached_skills,
    turn_attached_skills,
)
from palatium_ai.application.tools.executor import ToolExecutor
from palatium_ai.domain.agents.agent_config import AgentConfig
from palatium_ai.domain.agents.contracts import AgentContext
from palatium_ai.domain.mcp.models import MCPToolResult
from palatium_ai.domain.skills.attached import MAX_ATTACHED_SKILLS, parse_attached_skill_names
from palatium_ai.domain.skills.types import SkillSummary
from palatium_ai.infrastructure.skills.filesystem_skill_catalog import FilesystemSkillCatalog
from palatium_ai.presentation.api.routers import intents as intents_router

_SKILL_BODY = "# Reference\n\nProcedure body.\n"
_LONG_DESCRIPTION = "Use when the ask is an investor report; " + "Триггеры: отчёт, выручка, динамика. " * 6


def _write_skill(root: Path, name: str, *, description: str) -> None:
    skill_dir = root / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    quoted = '"' + description.replace('"', "'") + '"'
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\nversion: 1.0.0\ndescription: {quoted}\n---\n\n# {name}\n",
        encoding="utf-8",
    )
    (skill_dir / "reference.md").write_text(_SKILL_BODY, encoding="utf-8")


@pytest.fixture()
def catalog(tmp_path: Path) -> FilesystemSkillCatalog:
    _write_skill(tmp_path, "quarterly-report", description=_LONG_DESCRIPTION)
    _write_skill(tmp_path, "meeting-minutes", description="Use when the ask is meeting minutes.")
    _write_skill(tmp_path, "translation", description="Use when the ask is a translation.")
    return FilesystemSkillCatalog((str(tmp_path),), base_dir=tmp_path)


# ── the request contract ────────────────────────────────────────────────────────


def test_pins_are_deduped_and_kept_in_attach_order() -> None:
    assert parse_attached_skill_names(["b", "a", "b", " a "]) == ("b", "a")


def test_no_pins_is_the_absence_of_a_value_not_a_guess() -> None:
    assert parse_attached_skill_names(None) == ()
    assert parse_attached_skill_names([]) == ()


def test_an_unsafe_pin_is_refused_rather_than_sanitized() -> None:
    with pytest.raises(ValueError, match="unsafe skill name"):
        parse_attached_skill_names(["../etc/passwd"])


def test_the_pin_cap_is_enforced() -> None:
    too_many = [f"skill-{index}" for index in range(MAX_ATTACHED_SKILLS + 1)]
    with pytest.raises(ValueError, match="at most"):
        parse_attached_skill_names(too_many)


# ── the per-turn scope ─────────────────────────────────────────────────────────


def test_pins_do_not_outlive_the_turn() -> None:
    assert current_attached_skills() == ()
    with turn_attached_skills(["meeting-minutes"]):
        assert current_attached_skills() == ("meeting-minutes",)
    assert current_attached_skills() == (), "a pin must not leak into the next turn"


def test_the_scope_is_nestable_so_a_resume_starts_from_its_own_pins() -> None:
    with turn_attached_skills(["meeting-minutes"]):
        with turn_attached_skills(["translation"]):
            assert current_attached_skills() == ("translation",)
        assert current_attached_skills() == ("meeting-minutes",)


# ── the catalog row ───────────────────────────────────────────────────────────


def test_a_pinned_row_leads_the_catalog_and_is_marked(catalog: FilesystemSkillCatalog) -> None:
    text = catalog.format_catalog(max_chars=8_000, pinned=["translation"])

    lines = [line for line in text.splitlines() if line.startswith("- ")]
    assert lines[0].startswith("- translation [pinned]"), lines[0]
    assert all("[pinned]" not in line for line in lines[1:])


def test_a_pin_keeps_its_description_when_the_budget_squeezes(tmp_path: Path) -> None:
    """The user attached this skill; the relevance budget may not summarize it away."""
    _write_skill(tmp_path, "quarterly-report", description=_LONG_DESCRIPTION)
    for index in range(8):
        _write_skill(
            tmp_path,
            f"filler-{index:02d}",
            description="Use when the ask matches this filler scenario; " + "Триггеры: отчёт, выручка, динамика. " * 3,
        )
    squeezed_catalog = FilesystemSkillCatalog((str(tmp_path),), base_dir=tmp_path)

    text = squeezed_catalog.format_catalog(max_chars=900, pinned=["quarterly-report"])

    pinned_line = next(line for line in text.splitlines() if line.startswith("- quarterly-report"))
    assert _LONG_DESCRIPTION.strip() in pinned_line
    assert "[pinned]" in pinned_line
    assert "…" in text, "the unpinned rows pay for the pin"
    assert "filler-00" in text, "compression clips descriptions, it never drops a row"


def test_a_pin_survives_even_a_budget_that_holds_nothing_else(catalog: FilesystemSkillCatalog) -> None:
    """The floor may drop rows, never the row the user chose on screen."""
    text = catalog.format_catalog(max_chars=200, pinned=["quarterly-report"])

    assert "- quarterly-report [pinned]" in text
    assert "omitted by catalog budget" in text


def test_an_opted_out_skill_cannot_be_resurrected_by_a_pin(catalog: FilesystemSkillCatalog) -> None:
    text = catalog.format_catalog(max_chars=8_000, exclude=frozenset({"translation"}), pinned=["translation"])

    assert "translation" not in text
    assert "[pinned]" not in text


def test_an_unknown_pin_is_dropped_instead_of_failing_the_turn(catalog: FilesystemSkillCatalog) -> None:
    text = catalog.format_catalog(max_chars=8_000, pinned=["deleted-yesterday"])

    assert "deleted-yesterday" not in text
    assert "meeting-minutes" in text


def test_no_pins_renders_the_pre_pin_catalog(catalog: FilesystemSkillCatalog) -> None:
    assert catalog.format_catalog(max_chars=8_000) == catalog.format_catalog(max_chars=8_000, pinned=())


# ── the two readers ───────────────────────────────────────────────────────────


class _RecordingCatalog:
    """Minimal catalog port that records how the builder called it."""

    def __init__(self) -> None:
        self.pinned: Sequence[str] = ()

    def list_summaries(self) -> tuple[SkillSummary, ...]:
        return (SkillSummary(name="meeting-minutes", description="minutes"),)

    def get_reference(self, name: str) -> None:
        return None

    def get_detail(self, name: str) -> None:
        return None

    def read_file(self, name: str, path: str) -> None:
        return None

    def format_catalog(
        self,
        *,
        max_chars: int,
        query: str = "",
        exclude: object = frozenset(),
        extra_summaries: Sequence[SkillSummary] = (),
        pinned: Sequence[str] = (),
    ) -> str:
        self.pinned = pinned
        return "(recorded)"


@pytest.mark.asyncio()
async def test_the_context_builder_reads_the_pin_from_the_turn_not_the_dialog() -> None:
    recorder = _RecordingCatalog()
    builder = ContextBuilder(skill_catalog=recorder)  # type: ignore[arg-type]

    with turn_attached_skills(["meeting-minutes"]):
        await builder.build(["skill_catalog"], thread_id="t1", instruction="протокол")

    assert recorder.pinned == ("meeting-minutes",)


class _RecordingRegistry:
    """Answers ``skill_reference`` for any name and records the call order."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def list_servers(self) -> list[str]:
        return ["platform"]

    async def list_tools(self, server_name: str) -> list[object]:
        return []

    async def list_tool_summaries(self, server_name: str) -> list[object]:
        return []

    async def get_tool(self, server_name: str, tool_name: str) -> object | None:
        return None

    async def call_tool(
        self,
        server_name: str,
        tool_call: object,
        *,
        allow_unpinned: bool = False,
    ) -> object:
        tool_name = getattr(tool_call, "name", "")
        self.calls.append(str(tool_name))
        name = getattr(tool_call, "arguments", {}).get("name")
        payload = {
            "tool": "skill_reference",
            "name": name,
            "kind": "reference",
            "truncated": False,
            "content": _SKILL_BODY,
        }
        return MCPToolResult(
            content=[{"type": "text", "text": json.dumps(payload)}],
            is_error=False,
        )


_CATALOG_TEXT = (
    "Procedural skills (call skill_reference for details):\n"
    "- quarterly-report [pinned] [+ref]: investor report\n"
    "- meeting-minutes [+ref]: meeting minutes"
)


def _config(*tools: str) -> AgentConfig:
    return AgentConfig(name="coder", role="coder", model_tier="mid", allowed_tools=tools)


@pytest.mark.asyncio()
async def test_a_pinned_body_is_loaded_even_without_any_word_overlap() -> None:
    """The chip says «use this skill»; a relevance miss must not turn it into decoration."""
    registry = _RecordingRegistry()
    with turn_attached_skills(["quarterly-report"]):
        text = await hydrate_skill_references(
            catalog_text=_CATALOG_TEXT,
            user_text="посчитай, пожалуйста",
            tool_executor=ToolExecutor(_config("mcp:platform.skill_reference")),
            mcp_registry=registry,  # type: ignore[arg-type]
            context=AgentContext(thread_id="t1"),
        )

    assert registry.calls == ["skill_reference"]
    assert "skill:quarterly-report" in text


@pytest.mark.asyncio()
async def test_a_pin_and_a_selected_skill_are_not_loaded_twice() -> None:
    registry = _RecordingRegistry()
    with turn_attached_skills(["meeting-minutes"]):
        text = await hydrate_skill_references(
            catalog_text=_CATALOG_TEXT,
            user_text="протокол совещания с решениями",
            tool_executor=ToolExecutor(_config("mcp:platform.skill_reference")),
            mcp_registry=registry,  # type: ignore[arg-type]
            context=AgentContext(thread_id="t1"),
        )

    assert registry.calls == ["skill_reference"]
    assert text.count("skill:meeting-minutes") == 1


@pytest.mark.asyncio()
async def test_without_pins_hydration_is_unchanged() -> None:
    registry = _RecordingRegistry()
    text = await hydrate_skill_references(
        catalog_text=_CATALOG_TEXT,
        user_text="invoices and totals",
        tool_executor=ToolExecutor(_config("mcp:platform.skill_reference")),
        mcp_registry=registry,  # type: ignore[arg-type]
        context=AgentContext(thread_id="t1"),
    )

    assert registry.calls == []
    assert text == ""


# ── the HTTP boundary ─────────────────────────────────────────────────────────


@pytest.mark.asyncio()
async def test_the_request_carries_pins_into_the_turn() -> None:
    seen: dict[str, object] = {}

    def _process_stream(**kwargs: object) -> object:
        seen.update(kwargs)

        async def _gen():
            yield {"event": "result", "result": {"task_id": "t1", "status": "success"}}

        return _gen()

    app = FastAPI()
    app.include_router(intents_router.router, prefix="/intents")
    principal = MagicMock(subject="u1", org_id="o1")
    resources = MagicMock()
    resources.intent_service.process_stream = _process_stream

    with (
        patch.object(intents_router, "get_principal", return_value=principal),
        patch.object(intents_router, "principal_is_admin", return_value=False),
        patch.object(intents_router, "get_app_resources", return_value=resources),
    ):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/intents/process/stream",
                json={
                    "text": "сделай отчёт",
                    "thread_id": "th1",
                    "attached_skills": ["quarterly-report", "meeting-minutes"],
                },
            )

    assert response.status_code == 200
    assert seen["attached_skills"] == ("quarterly-report", "meeting-minutes")


@pytest.mark.asyncio()
async def test_an_unsafe_name_never_reaches_the_turn() -> None:
    called = False

    def _process_stream(**kwargs: object) -> object:
        nonlocal called
        called = True

        async def _gen():
            yield {"event": "done"}

        return _gen()

    app = FastAPI()
    app.include_router(intents_router.router, prefix="/intents")
    principal = MagicMock(subject="u1", org_id="o1")
    resources = MagicMock()
    resources.intent_service.process_stream = _process_stream

    with (
        patch.object(intents_router, "get_principal", return_value=principal),
        patch.object(intents_router, "principal_is_admin", return_value=False),
        patch.object(intents_router, "get_app_resources", return_value=resources),
    ):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/intents/process/stream",
                json={"text": "сделай отчёт", "thread_id": "th1", "attached_skills": ["../etc"]},
            )

    assert response.status_code == 422
    assert called is False
