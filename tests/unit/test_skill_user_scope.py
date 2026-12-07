# tests/unit/test_skill_user_scope.py

"""The agent's skill path reaches the caller's own skills, not just the shipped catalog.

Stage 3b stores a user skill as a row. Two readers must agree about it: the JIT catalog
string (what the selector can pick) and ``skill_reference`` / ``skill_search`` (what the
turn can actually load). These tests pin both, plus the trusted-actor plumbing that keeps
the lookup scoped: a tool call carries who is asking by context, never by model arguments.
"""

from __future__ import annotations

import json

from pathlib import Path

import pytest

from palatium_ai.application.services.context_builder import ContextBuilder
from palatium_ai.application.tools.mcp import MCPToolCallParams, call_mcp_tool
from palatium_ai.domain.mcp.models import MCPToolCall, MCPToolResult
from palatium_ai.domain.policies.actor_scope import actor_scope, current_actor
from palatium_ai.domain.skills.types import (
    SkillDetail,
    SkillFileContent,
    SkillReference,
    SkillSummary,
)
from palatium_ai.domain.skills.user_skill import UserSkillRecord
from palatium_ai.infrastructure.mcp.skill_tool_ops import skill_reference, skill_search
from palatium_ai.infrastructure.skills.filesystem_skill_catalog import FilesystemSkillCatalog

pytestmark = pytest.mark.asyncio()

_MY_SKILL = """---
name: equity-memo
description: Write an equity memo in our house style
version: 0.1.0
category: documents
---
# Equity memo

Read `reference.md` first.
"""
_MY_REFERENCE = "## source\nMargin expanded 200 bps.\n"


def _product_skill(root: Path, name: str = "meeting-minutes") -> FilesystemSkillCatalog:
    skill_dir = root / name
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\nversion: 1.0.0\ndescription: Minutes of decisions.\n---\n\n# Minutes\n",
        encoding="utf-8",
    )
    return FilesystemSkillCatalog([str(root)], product_lock_path=root / "lock.json")


class _FakeCatalog:
    """Product catalog fake with one shipped skill and no files on disk."""

    def __init__(self) -> None:
        self.summary = SkillSummary(
            name="meeting-minutes",
            description="Minutes of decisions.",
            version="1.0.0",
        )

    def list_summaries(self) -> tuple[SkillSummary, ...]:
        return (self.summary,)

    def get_reference(self, name: str) -> SkillReference | None:
        return None

    def get_detail(self, name: str) -> SkillDetail | None:
        return None

    def read_file(self, name: str, path: str) -> SkillFileContent | None:
        return None

    def format_catalog(self, *, max_chars: int, query: str = "", exclude: frozenset[str] = frozenset()) -> str:
        return "- meeting-minutes: Minutes of decisions."


class _FakeStore:
    def __init__(self, *, records: tuple[UserSkillRecord, ...] = (), fail: bool = False) -> None:
        self.records = records
        self.fail = fail
        self.lookups: list[tuple[str, str]] = []

    async def list_skills(self, *, user_id: str) -> tuple[UserSkillRecord, ...]:
        if self.fail:
            raise RuntimeError("database is down")
        return tuple(record for record in self.records if record.user_id == user_id)

    async def get_skill(self, *, user_id: str, name: str) -> UserSkillRecord | None:
        self.lookups.append((user_id, name))
        if self.fail:
            raise RuntimeError("database is down")
        return next(
            (record for record in self.records if record.user_id == user_id and record.name == name),
            None,
        )

    async def upsert_skill(self, *, record: UserSkillRecord) -> UserSkillRecord:
        raise AssertionError("read path must not write")

    async def delete_skill(self, *, user_id: str, name: str) -> bool:
        raise AssertionError("read path must not delete")


def _my_record(user_id: str = "user-1") -> UserSkillRecord:
    return UserSkillRecord(
        user_id=user_id,
        org_id="org-1",
        name="equity-memo",
        description="Write an equity memo in our house style",
        version="0.1.0",
        category="documents",
        skill_md=_MY_SKILL,
        reference_md=_MY_REFERENCE,
    )


async def test_reference_falls_back_to_the_callers_own_skill() -> None:
    result = await skill_reference(
        _FakeCatalog(),
        {"name": "equity-memo"},
        user_store=_FakeStore(records=(_my_record(),)),
        user_id="user-1",
    )
    assert result.is_error is False
    payload = json.loads(str(result.content[0]["text"]))
    assert payload["origin"] == "user"
    assert "Margin expanded" in payload["content"]


async def test_a_row_of_another_user_is_not_a_fallback() -> None:
    store = _FakeStore(records=(_my_record(user_id="someone-else"),))
    result = await skill_reference(
        _FakeCatalog(),
        {"name": "equity-memo"},
        user_store=store,
        user_id="user-1",
    )
    assert result.is_error is True
    assert store.lookups == [("user-1", "equity-memo")]


async def test_no_actor_means_no_personal_lookup() -> None:
    store = _FakeStore(records=(_my_record(),))
    result = await skill_reference(_FakeCatalog(), {"name": "equity-memo"}, user_store=store, user_id="")
    assert result.is_error is True
    assert store.lookups == []


async def test_search_ranks_the_callers_skill_with_the_shipped_ones() -> None:
    result = await skill_search(
        _FakeCatalog(),
        {"query": "equity memo house style", "limit": "5"},
        user_store=_FakeStore(records=(_my_record(),)),
        user_id="user-1",
    )
    assert result.is_error is False
    payload = json.loads(str(result.content[0]["text"]))
    names = [match["name"] for match in payload["matches"]]
    assert "equity-memo" in names
    assert {match["name"]: match["origin"] for match in payload["matches"]}["equity-memo"] == "user"


async def test_the_prompt_catalog_carries_the_callers_skill(tmp_path: Path) -> None:
    catalog = _product_skill(tmp_path)
    builder = ContextBuilder(
        skill_catalog=catalog,
        skill_catalog_max_chars=4_000,
        user_skill_store=_FakeStore(records=(_my_record(),)),
    )
    context = await builder.build(["skill_catalog"], thread_id="thread-1", user_id="user-1", instruction="")
    text = context["skill_catalog"]
    assert "meeting-minutes" in text
    assert "equity-memo" in text, "a skill only the selector can see is unreachable"


async def test_another_users_catalog_does_not_leak(tmp_path: Path) -> None:
    catalog = _product_skill(tmp_path)
    builder = ContextBuilder(
        skill_catalog=catalog,
        skill_catalog_max_chars=4_000,
        user_skill_store=_FakeStore(records=(_my_record(user_id="user-2"),)),
    )
    context = await builder.build(["skill_catalog"], thread_id="thread-1", user_id="user-1", instruction="")
    assert "equity-memo" not in context["skill_catalog"]


async def test_a_broken_store_degrades_to_the_product_catalog(tmp_path: Path) -> None:
    catalog = _product_skill(tmp_path)
    builder = ContextBuilder(
        skill_catalog=catalog,
        skill_catalog_max_chars=4_000,
        user_skill_store=_FakeStore(fail=True),
    )
    context = await builder.build(["skill_catalog"], thread_id="thread-1", user_id="user-1", instruction="")
    assert "meeting-minutes" in context["skill_catalog"]


class _ActorCapturingRegistry:
    """Registry fake: records who was in scope when the tool actually ran."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, str]] = []

    async def call_tool(
        self,
        server_name: str,
        tool_call: MCPToolCall,
        *,
        allow_unpinned: bool = False,
    ) -> MCPToolResult:
        actor = current_actor()
        self.seen.append((actor.user_id, actor.org_id))
        return MCPToolResult(content=[{"type": "text", "text": "{}"}], is_error=False)


async def test_call_mcp_tool_publishes_the_trusted_actor() -> None:
    registry = _ActorCapturingRegistry()
    outcome = await call_mcp_tool(
        MCPToolCallParams(
            server_name="platform",
            tool_name="skill_reference",
            arguments={"name": "equity-memo"},
            actor_user_id="user-1",
            actor_org_id="org-1",
        ),
        registry,  # type: ignore[arg-type]  # structural fake of MCPRegistryPort
    )
    assert outcome.is_error is False
    assert registry.seen == [("user-1", "org-1")]
    # The scope is restored: no later call inherits this turn's identity.
    assert current_actor().user_id == ""


async def test_the_scope_is_nested_safe() -> None:
    with actor_scope(user_id="outer", org_id="org"):
        with actor_scope(user_id="inner"):
            assert current_actor().user_id == "inner"
        assert current_actor().user_id == "outer"
    assert current_actor().user_id == ""
