# tests/unit/test_skill_search_tool.py

"""``mcp:platform.skill_search`` — retrieval over the full index (ADR-0016)."""

from __future__ import annotations

import json

import pytest

from palatium_ai.domain.mcp.platform_schemas import PLATFORM_SKILL_SEARCH_SCHEMA
from palatium_ai.domain.mcp.tool_policy import iter_platform_pins
from palatium_ai.domain.skills.types import SkillSummary
from palatium_ai.infrastructure.mcp.skill_tool_ops import skill_search


class _FakeCatalog:
    """Minimal read port: ``skill_search`` reads summaries only, never bodies."""

    def __init__(self, summaries: tuple[SkillSummary, ...]) -> None:
        self._summaries = summaries

    def list_summaries(self) -> tuple[SkillSummary, ...]:
        return self._summaries


def _summary(name: str, description: str, *, has_reference: bool = True) -> SkillSummary:
    return SkillSummary(name=name, description=description, version="1.0.0", has_reference=has_reference)


_CATALOG = _FakeCatalog(
    (
        _summary("meeting-minutes", "Протокол совещания: участники, решения, поручения и сроки."),
        _summary("data-analysis", "Анализ таблицы: метрики, выбросы, вывод по данным."),
        _summary("plan-and-okr", "План работ и OKR: цели, вехи, приоритеты, критерии готовности."),
    )
)


def _payload(result: object) -> dict[str, object]:
    content = result.content  # type: ignore[attr-defined]
    return json.loads(content[0]["text"])


@pytest.mark.asyncio()
async def test_search_returns_qualified_matches_with_descriptions() -> None:
    result = await skill_search(_CATALOG, {"query": "нужен протокол совещания с решениями"})
    payload = _payload(result)
    assert payload["tool"] == "skill_search"
    assert payload["total"] >= 1
    names = [match["name"] for match in payload["matches"]]  # type: ignore[union-attr]
    assert names[0] == "meeting-minutes"
    first = payload["matches"][0]  # type: ignore[index]
    # The full description travels, not the shortened catalog stub: the caller needs
    # the same text the catalog would have carried to keep ranking identical.
    assert "поручения" in first["description"]
    assert first["has_reference"] is True
    assert first["shared"] >= 1


@pytest.mark.asyncio()
async def test_search_returns_nothing_when_no_concept_overlaps() -> None:
    result = await skill_search(_CATALOG, {"query": "привет как дела"})
    payload = _payload(result)
    assert payload["matches"] == []
    assert payload["total"] == 0
    assert payload["truncated"] is False


@pytest.mark.asyncio()
async def test_search_truncates_at_limit_and_says_so() -> None:
    result = await skill_search(
        _CATALOG,
        {"query": "протокол совещания решения поручения сроки анализ таблицы метрики план", "limit": "1"},
    )
    payload = _payload(result)
    assert len(payload["matches"]) == 1  # type: ignore[arg-type]
    assert payload["returned"] == 1
    assert payload["truncated"] is (payload["total"] > 1)  # type: ignore[operator]


@pytest.mark.parametrize("raw, expected", (("999", 10), ("0", 1), ("3", 3), ("abc", 5), ("", 5)))
@pytest.mark.asyncio()
async def test_limit_is_clamped_and_garbage_falls_back(raw: str, expected: int) -> None:
    result = await skill_search(
        _CATALOG,
        {"query": "протокол совещания решения поручения сроки анализ таблицы метрики план", "limit": raw},
    )
    payload = _payload(result)
    assert len(payload["matches"]) <= expected  # type: ignore[arg-type]


@pytest.mark.asyncio()
async def test_blank_query_is_an_error() -> None:
    result = await skill_search(_CATALOG, {"query": "  "})
    assert result.is_error is True
    assert "query" in _payload(result)["error"]


@pytest.mark.asyncio()
async def test_missing_catalog_is_an_error_not_an_exception() -> None:
    result = await skill_search(None, {"query": "протокол"})
    assert result.is_error is True


def test_pin_is_read_only_low_risk_without_hitl() -> None:
    pins = dict(iter_platform_pins())
    pin = pins["mcp:platform.skill_search"]
    assert pin.side_effect == "read"
    assert pin.risk_tier == "low"
    assert pin.requires_hitl is False


def test_schema_requires_a_query_and_bounds_the_limit() -> None:
    assert PLATFORM_SKILL_SEARCH_SCHEMA["required"] == ["query"]
    props = PLATFORM_SKILL_SEARCH_SCHEMA["properties"]
    assert props["query"]["maxLength"] == 500  # type: ignore[index]
    assert props["limit"]["maxLength"] == 2  # type: ignore[index]
