"""Deterministic Formatter paths never paint an untrusted envelope (S2 / V3, ADR 0025).

The four paths covered here are the ones that turn already-written text into a
``ContentDocument`` without a model, plus the transient chat preview. Their input may
be a worker draft that *contains* a tool envelope (the worker is the one who read the
tool), so each path must either hand the turn to the Formatter LLM or unwrap the
envelope before showing anything.
"""

from __future__ import annotations

import asyncio

from collections.abc import Iterator

import pytest

from palatium_ai.application.agents.formatter.deterministic import aligned_document_from_source
from palatium_ai.application.agents.formatter.fallback import fallback_document
from palatium_ai.application.agents.formatter.fast_path import try_formatter_fast_path
from palatium_ai.application.agents.formatter.llm_stream import first_token_fallback_watch
from palatium_ai.application.agents.formatter.stream_delta import FormatterMarkdownEmitter
from palatium_ai.application.agents.formatter.worker_writer import render_worker_document
from palatium_ai.application.services.turn_sse_bridge import TurnSseBridge, turn_sse_bridge
from palatium_ai.core.prompting.fences import (
    close_marker,
    fence,
    fence_header,
    header_prefix,
    strip_all_envelopes,
)
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.memory.tool_output import wrap_untrusted_tool_output
from palatium_ai.domain.policies.untrusted_envelope import UntrustedEnvelopePolicy

_PROSE = "Договор действует до 31.12. Продление — письменным соглашением сторон."


def _fenced(body: str = _PROSE) -> str:
    return wrap_untrusted_tool_output(body, source="mcp:platform.read_file")


def _task(
    *,
    summary: str,
    capabilities: tuple[str, ...] = (),
    task_kind: str = "knowledge_request",
) -> FormatterInput:
    packet = ContextPacket(
        task_id="t1",
        user_text="дай текст файла",
        task_kind=task_kind,
        route="researcher",
        route_plan="answer",
        requires_mcp=False,
        execution_plan=ToolExecutionPlan(strategy="reason_only", requires_tool_call=False, rationale="r"),
        context_summary="s",
        candidate_capabilities=capabilities,
    )
    return FormatterInput(
        task_id="t1",
        context_packet=packet,
        worker_summary=summary,
        response_locale="ru-RU",
    )


def _drain(bridge: TurnSseBridge) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []
    while not bridge.queue.empty():
        events.append(bridge.queue.get_nowait())
    return events


@pytest.fixture()
def bridge() -> Iterator[TurnSseBridge]:
    current = TurnSseBridge()
    with turn_sse_bridge(current):
        yield current


# --- grammar -------------------------------------------------------------------


def test_strip_all_envelopes_unwraps_body_kinds() -> None:
    assert strip_all_envelopes(_fenced()) == _PROSE
    label = fence("hitl_label", "Продолжить")
    # ``hitl_label`` has no ``>>>`` in its header; the general stripper must still unwrap it.
    assert strip_all_envelopes(f"before\n{label}\nafter") == "before\nПродолжить\nafter"


def test_strip_all_envelopes_deletes_header_only_lines() -> None:
    resume = fence_header("hitl_resume", kind="file_choice", action_id="a1", option_kind="confirm")
    assert strip_all_envelopes(f"{resume}\n{_PROSE}") == _PROSE


def test_strip_all_envelopes_unwraps_attachment_notice() -> None:
    notice = fence("attachment", "тело файла", name="dogovor.pdf")

    assert strip_all_envelopes(f"{_PROSE}\n{notice}") == f"{_PROSE}\nтело файла"


def test_unclosed_marker_is_left_but_cannot_be_painted_as_protocol() -> None:
    quoted = f"see {header_prefix('tool_output')} source=x>>> leftover"

    # Detection is loose on purpose: a one-line or unclosed marker pair is still a token
    # a deterministic emitter must not paint.
    assert UntrustedEnvelopePolicy.carries_envelope(quoted) is True
    assert strip_all_envelopes(quoted) == quoted
    assert "<<" not in UntrustedEnvelopePolicy.preview(quoted, max_chars=200)
    assert "<<" not in UntrustedEnvelopePolicy.unwrap(quoted)


def test_one_line_marker_pair_cannot_reach_a_document_raw() -> None:
    inline = f"{header_prefix('tool_output')} source=x>>> {_PROSE} {close_marker('tool_output')}"

    unwrapped = UntrustedEnvelopePolicy.unwrap(inline)

    assert "<<" not in unwrapped
    assert _PROSE.split()[0] in unwrapped


def test_unwrap_keeps_two_angle_runs_in_payload() -> None:
    # A verbatim extract may contain shifts or a heredoc; only ``<<<`` can be an opener.
    payload = "std::cout << value;\nbash <<EOF"
    assert UntrustedEnvelopePolicy.unwrap(payload) == payload


def _fenced_only_marker() -> str:
    # An envelope whose body is blank still parses; nothing a human may read remains.
    return fence("tool_output", "   ", source="mcp:platform.read_file")


def test_policy_reports_and_unwraps_only_complete_envelopes() -> None:
    assert UntrustedEnvelopePolicy.carries_envelope(_PROSE) is False
    assert UntrustedEnvelopePolicy.carries_envelope(_fenced()) is True
    assert UntrustedEnvelopePolicy.unwrap(_fenced()) == _PROSE
    assert UntrustedEnvelopePolicy.unwrap(_fenced_only_marker()) == ""


# --- path 1: emergency fallback ------------------------------------------------


def test_fallback_never_paints_an_envelope() -> None:
    document = fallback_document(_task(summary=_fenced()), {})

    assert document is not None
    assert close_marker("tool_output") not in document.plain_text()
    assert header_prefix("tool_output") not in document.plain_text()
    assert _PROSE.split()[0] in document.plain_text()


def test_fallback_with_envelope_only_source_is_an_honest_failure() -> None:
    # No LLM is left to treat the envelope as data, and the payload is empty: returning a
    # document here would print the protocol as the assistant's own answer.
    assert fallback_document(_task(summary=_fenced_only_marker()), {}) is None


def test_aligned_document_from_source_is_the_single_choke_point() -> None:
    document, _mode = aligned_document_from_source(_fenced(), task_input=_task(summary=_fenced()))

    assert header_prefix("tool_output") not in document.plain_text()
    assert _PROSE.split()[0] in document.plain_text()


# --- path 2: worker-owned GFM render -------------------------------------------


def test_worker_render_refuses_a_draft_with_an_envelope() -> None:
    decision = render_worker_document(_task(summary=_fenced()), worker_confidence=0.9)

    assert decision.document is None
    assert decision.reason == "untrusted_envelope"


def test_worker_render_still_renders_envelope_free_draft() -> None:
    decision = render_worker_document(_task(summary=_PROSE), worker_confidence=0.9)

    assert decision.rendered
    assert decision.document is not None


# --- path 3: fast path (verbatim / policy refusal bypassed the old signal) ------


def test_fast_path_verbatim_turn_with_envelope_goes_to_the_llm() -> None:
    result = try_formatter_fast_path(
        task_input=_task(summary=_fenced(), capabilities=("verbatim_extraction",)),
        task_kind="knowledge_request",
        selected_strategy="retrieve_then_reason",
        worker_confidence=0.9,
    )

    assert result is None


def test_fast_path_policy_refusal_with_envelope_goes_to_the_llm() -> None:
    task_input = _task(summary=_fenced()).model_copy(update={"policy_refusal": True})
    result = try_formatter_fast_path(
        task_input=task_input,
        task_kind="knowledge_request",
        selected_strategy="direct_tool_call",
        worker_confidence=0.0,
    )

    assert result is None


def test_fast_path_plain_prose_without_envelope_still_skips_llm() -> None:
    result = try_formatter_fast_path(
        task_input=_task(summary=_PROSE),
        task_kind="knowledge_request",
        selected_strategy="reason_only",
        worker_confidence=0.9,
    )

    assert result is not None


# --- path 4: first-token preview ------------------------------------------------


async def _preview_events(
    monkeypatch: pytest.MonkeyPatch,
    bridge: TurnSseBridge,
    worker_summary: str,
) -> list[dict[str, object]]:
    monkeypatch.setattr(
        "palatium_ai.application.agents.formatter.llm_stream._fallback_budget_seconds",
        lambda: 0.0,
    )
    emitter = FormatterMarkdownEmitter.bind()
    assert emitter is not None
    _on_delta, cancel = first_token_fallback_watch(emitter, worker_summary=worker_summary)
    await asyncio.sleep(0.05)
    await cancel()
    return _drain(bridge)


@pytest.mark.asyncio()
async def test_preview_paints_nothing_when_the_payload_is_blank(
    monkeypatch: pytest.MonkeyPatch,
    bridge: TurnSseBridge,
) -> None:
    # A protocol header is not progress: with nothing a human may read, the watch must
    # stay silent instead of filling the 8-second gap with the envelope.
    events = await _preview_events(monkeypatch, bridge, _fenced_only_marker())

    assert events == []


@pytest.mark.asyncio()
async def test_preview_keeps_the_payload_and_drops_the_envelope(
    monkeypatch: pytest.MonkeyPatch,
    bridge: TurnSseBridge,
) -> None:
    events = await _preview_events(monkeypatch, bridge, _fenced())

    text = "".join(str(event.get("content") or event.get("delta") or "") for event in events)
    assert _PROSE.split()[0] in text
    assert "<<" not in text
