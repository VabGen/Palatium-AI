"""Compare scope=all over attachment budget → honest refuse, no silent truncate."""

from __future__ import annotations

from uuid import uuid4

from palatium_ai.application.agents.researcher.mcp_path import (
    _MAX_PLURAL_READ_FILES,
    _plural_read_over_budget_output,
)


def test_plural_read_budget_constant_and_honest_copy() -> None:
    assert _MAX_PLURAL_READ_FILES == 4
    out = _plural_read_over_budget_output(uuid4())
    assert out.status == "partial"
    assert out.error_message == "plural_read_over_budget"
    summary = str(out.output.summary)  # type: ignore[union-attr]
    assert str(_MAX_PLURAL_READ_FILES) in summary
    assert "слишком много" in summary.casefold() or "лимит" in summary.casefold()
    assert "молча" in summary.casefold()
