"""F10: a worker wire payload must not be painted as paragraphs (C12).

The old test was a prefix guess — ``startswith("{")`` plus ``'"summary"'`` in the first
200 characters. It missed a reordered or nested payload, a short prose lead-in, and a
payload whose ``summary`` sits past the window; each of those reached the GFM parser and
shipped braille-like braces to the user.

The reliable test is a parse: a JSON *object* carrying wire keys is not GFM. A JSON
array or a bare scalar is ordinary text and stays on the preserving path.
"""

from __future__ import annotations

from palatium_ai.application.agents.formatter.config import MIN_PIPELINE_CONFIDENCE
from palatium_ai.application.agents.formatter.worker_writer import render_worker_document
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan

_CONFIDENT = MIN_PIPELINE_CONFIDENCE + 0.2


def _task(summary: str) -> FormatterInput:
    return FormatterInput(
        task_id="t-json-bleed",
        context_packet=ContextPacket(
            task_id="t-json-bleed",
            user_text="summarise the plan",
            task_kind="knowledge_request",
            route="researcher",
            route_plan="answer",
            requires_mcp=False,
            execution_plan=ToolExecutionPlan(
                strategy="reason_only",
                requires_tool_call=False,
                rationale="r",
            ),
            context_summary="s",
        ),
        worker_summary=summary,
        response_locale="en-US",
    )


def _text_of(document: object) -> str:
    blocks = getattr(document, "blocks", ())
    return "\n".join(str(getattr(block, "text", "")) for block in blocks)


def test_a_reordered_payload_is_unwrapped_not_painted() -> None:
    """A flat payload is already unwrapped by ``WorkerProsePolicy`` — the answer is the
    summary, never the braces, even when ``summary`` sits past the old 200-char window.
    """
    payload = '{"kind": "analysis", "padding": "' + ("x" * 300) + '", "summary": "Ship on Friday."}'

    decision = render_worker_document(_task(payload), worker_confidence=_CONFIDENT)

    assert decision.reason == "rendered"
    assert decision.document is not None
    assert "Ship on Friday." in _text_of(decision.document)
    assert "{" not in _text_of(decision.document)


def test_a_nested_payload_without_a_summary_key_is_detected() -> None:
    """A wire object is a wire object: the top-level key set is what identifies it."""
    payload = '{"result": {"data": {"points": [1, 2, 3]}}}'

    decision = render_worker_document(_task(payload), worker_confidence=_CONFIDENT)

    assert decision.reason == "composition_required"


def test_a_short_prose_lead_in_does_not_hide_the_payload() -> None:
    """The model sometimes says "here is the JSON:" before it — the braces still leak."""
    payload = 'Sure, here it is:\n{"status": "success", "findings": []}'

    decision = render_worker_document(_task(payload), worker_confidence=_CONFIDENT)

    assert decision.reason == "composition_required"


def test_ordinary_prose_starting_with_a_brace_and_invalid_json_is_still_text() -> None:
    """A false positive here would cost the user a working answer: prose stays prose."""
    summary = "{not valid json} but this is prose, and it is the answer."

    decision = render_worker_document(_task(summary), worker_confidence=_CONFIDENT)

    assert decision.reason != "composition_required"


def test_a_plain_worker_answer_is_still_rendered() -> None:
    """The negative control: the preserving path must keep working."""
    decision = render_worker_document(
        _task("The plan is simple: ship on Friday, then review on Monday."),
        worker_confidence=_CONFIDENT,
    )

    assert decision.reason == "rendered"
    assert decision.document is not None
