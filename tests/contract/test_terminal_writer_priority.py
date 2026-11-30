"""SPEC-007 §3 — the terminal-answer producers are one ordered list; the order is the contract.

``nodes._terminal_formatter_result`` used to be an ``if`` ladder; a refactor into a single
tuple can silently reorder the reasons (budget > attachment failure > deterministic render >
MCP notice). Each reason carries a different claim about the turn, so the order is pinned
here as a table rather than trusted to the shape of the code.
"""

from __future__ import annotations

from typing import Any

import pytest

from palatium_ai.application.orchestration import nodes

#: Producer name → the state key it wins on. Kept as data so a new producer must add a row.
_PRODUCER_ORDER: tuple[str, ...] = (
    "budget_exhausted",
    "attachment_failure",
    "formatter_deterministic",
    "mcp_failure",
)


def _install(monkeypatch: pytest.MonkeyPatch, *, present: frozenset[str]) -> list[str]:
    """Replace every producer with a recorder; return the call log (name per consultation)."""
    seen: list[str] = []

    def _make(name: str, *, is_async: bool) -> Any:
        def _result() -> tuple[dict[str, Any], str] | None:
            seen.append(name)
            return ({"formatted": name}, name) if name in present else None

        def _producer(_state: dict[str, Any]) -> tuple[dict[str, Any], str] | None:
            return _result()

        async def _async_producer(_state: dict[str, Any]) -> tuple[dict[str, Any], str] | None:
            return _result()

        return _async_producer if is_async else _producer

    monkeypatch.setattr(
        nodes,
        "_budget_exhausted_formatter_result",
        _make("budget_exhausted", is_async=True),
    )
    monkeypatch.setattr(
        nodes,
        "_attachment_failure_formatter_result",
        _make("attachment_failure", is_async=False),
    )
    monkeypatch.setattr(
        nodes,
        "_formatter_deterministic_result",
        _make("formatter_deterministic", is_async=False),
    )
    monkeypatch.setattr(
        nodes,
        "_mcp_failure_formatter_result",
        _make("mcp_failure", is_async=False),
    )
    return seen


@pytest.mark.asyncio()
async def test_the_budget_stop_outranks_every_other_terminal_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A spent turn is answered by the exhaustion renderer and nothing else is consulted.

    Falling through to another producer after exhaustion would paint an answer the row does
    not owe (e.g. an MCP notice) and leave ``budget_exhausted_writer`` unimplemented.
    """
    seen = _install(monkeypatch, present=frozenset(_PRODUCER_ORDER))

    result = await nodes._terminal_formatter_result({"budget_exhausted": "calls"})

    assert result is not None
    assert result[1] == "budget_exhausted"
    assert seen == ["budget_exhausted"], "no other producer may run once the budget is gone"


@pytest.mark.asyncio()
@pytest.mark.parametrize(
    "present,expected_winner,expected_consulted",
    (
        (
            frozenset({"attachment_failure", "formatter_deterministic", "mcp_failure"}),
            "attachment_failure",
            ["attachment_failure"],
        ),
        (
            frozenset({"formatter_deterministic", "mcp_failure"}),
            "formatter_deterministic",
            ["attachment_failure", "formatter_deterministic"],
        ),
        (
            frozenset({"mcp_failure"}),
            "mcp_failure",
            ["attachment_failure", "formatter_deterministic", "mcp_failure"],
        ),
        (frozenset(), None, ["attachment_failure", "formatter_deterministic", "mcp_failure"]),
    ),
    ids=["attachment_outranks_render", "render_outranks_mcp_notice", "mcp_is_last", "nothing_owed"],
)
async def test_the_priority_table(
    monkeypatch: pytest.MonkeyPatch,
    present: frozenset[str],
    expected_winner: str | None,
    expected_consulted: list[str],
) -> None:
    seen = _install(monkeypatch, present=present)

    result = await nodes._terminal_formatter_result({})

    assert seen == expected_consulted
    assert (result[1] if result is not None else None) == expected_winner
