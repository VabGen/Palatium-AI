"""F13: two quiet logging/format defects (C15, C16).

C15 — ``fallback.invalid_output`` called ``logger.exception`` outside an ``except`` block.
Structlog records ``exc_info`` from the *current* exception, and there is none at that
point, so the log line claimed a failure without the traceback the level promises.

C16 — ``coverage_lines`` formatted a catalogue row with no guard. One broken row in one
locale (a lost placeholder, a stray brace) raised ``KeyError``/``IndexError`` inside the
renderer and killed the turn — a missing line is a missing line, not an exception.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from palatium_ai.application.agents.formatter import coverage_lines, fallback
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.evidence import Coverage
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.agents.messages import AgentInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan


class _LogSpy:
    """Records the level names structlog was asked to log at."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def exception(self, *_args: object, **_kwargs: object) -> None:
        self.calls.append("exception")

    def error(self, *_args: object, **_kwargs: object) -> None:
        self.calls.append("error")

    def warning(self, *_args: object, **_kwargs: object) -> None:
        self.calls.append("warning")


def _task_input() -> FormatterInput:
    packet = ContextPacket(
        task_id="t-invalid",
        user_text="format",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="answer",
        requires_mcp=False,
        execution_plan=ToolExecutionPlan(strategy="reason_only", requires_tool_call=False, rationale="r"),
        context_summary="s",
    )
    return FormatterInput(task_id="t-invalid", context_packet=packet, response_locale="en-US")


def test_invalid_output_does_not_claim_a_traceback_it_does_not_have(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stray ``logger.exception`` records an empty exc_info — log the error, not a lie."""
    spy = _LogSpy()
    monkeypatch.setattr(fallback, "logger", spy)

    fallback.invalid_output(
        input=AgentInput(task_id=uuid4(), trace_id="trace", instruction="format"),
        task_input=_task_input(),
        agent_role="formatter",
    )

    assert spy.calls == ["error"]


def _coverage() -> Coverage:
    return Coverage(
        unit_kind="page",
        units_total=2,
        units_read=1,
        findings_total=1,
        findings_with_evidence=1,
        requirements_total=0,
        requirements_met=0,
    )


@pytest.mark.parametrize("template", ("Read {nope} of {total} pages.", "Read {0} of {1} pages.", "Read { of pages."))
def test_a_broken_coverage_row_yields_no_line_instead_of_killing_the_turn(
    monkeypatch: pytest.MonkeyPatch,
    template: str,
) -> None:
    monkeypatch.setattr(coverage_lines._messages, "localized_message", lambda *_a, **_k: template)

    # A partial page read is the only state that formats the row; ``None`` would pass
    # this test without ever touching the template.
    assert coverage_lines.coverage_read_line(_coverage(), locale="en-US", read_complete=False) == ""


def test_a_working_coverage_row_still_renders(monkeypatch: pytest.MonkeyPatch) -> None:
    """Control: the guard must not turn every line into an empty one."""
    monkeypatch.setattr(
        coverage_lines._messages,
        "localized_message",
        lambda *_a, **_k: "Read {read} of {total} pages.",
    )

    assert coverage_lines.coverage_read_line(_coverage(), locale="en-US", read_complete=False) == "Read 1 of 2 pages."
