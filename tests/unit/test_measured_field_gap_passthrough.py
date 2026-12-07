"""A measured unconfirmed field must reach the Formatter, not a verbatim dump (H17).

Root cause of the H17 class: a whole-body extraction was sealed as «the answer» and the
deterministic fast path painted the letter, so the honest «поля нет в документе» line
never got a chance to render. A pending field is evidence that the body is *not* the
answer — passthrough must stop there and the Formatter composes the answer.
"""

from __future__ import annotations

from palatium_ai.application.agents.formatter.fast_path import (
    _passthrough_signals,
    try_formatter_fast_path,
)
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.formatter_fast_path import (
    FormatterFastPathPolicy,
    FormatterPassthroughSignals,
)
from palatium_ai.domain.policies.types import VERBATIM_EXTRACTION_CAPABILITY

BODY = "Письмо исх. № 77/02\nКому: ООО «Глобус»\nОтправитель: ООО «Меркурий»\nОтветственное лицо: ведущий специалист."


def _signals(**overrides: object) -> FormatterPassthroughSignals:
    base: dict[str, object] = {
        "source_chars": len(BODY),
        "worker_confident": True,
        "source_is_plain_prose": True,
        "locale_matches": True,
        "verbatim_requested": True,
    }
    base.update(overrides)
    return FormatterPassthroughSignals(**base)  # type: ignore[arg-type]


def _task(*, missing: tuple[str, ...] = (), scope: str = "coverage") -> FormatterInput:
    packet = ContextPacket(
        task_id="h17",
        user_text="какой ИНН у отправителя письма",
        task_kind="knowledge_request",  # type: ignore[arg-type]
        route="researcher",
        route_plan="read the single attachment",
        requires_mcp=False,
        candidate_capabilities=(VERBATIM_EXTRACTION_CAPABILITY,),
        execution_plan=ToolExecutionPlan(
            strategy="reason_only",  # type: ignore[arg-type]
            requires_tool_call=False,
            rationale="verbatim extraction from one file",
        ),
        context_summary="single attachment",
    )
    return FormatterInput(
        task_id="h17",
        context_packet=packet,
        worker_summary=BODY,
        worker_missing=missing,
        worker_missing_scope=scope,  # type: ignore[arg-type]
        response_locale="ru-RU",
    )


def test_the_policy_blocks_passthrough_when_a_field_gap_was_measured() -> None:
    decision = FormatterFastPathPolicy.decide(
        source_content=BODY,
        passthrough=_signals(measured_field_gap=True),
        passthrough_max_chars=4_000,
    )
    assert decision.skip_llm is False
    assert decision.reason == "measured_field_gap"


def test_a_coverage_gap_still_allows_the_verbatim_passthrough() -> None:
    """«Чего не хватило» is not a statement about the document — it must not block."""
    decision = FormatterFastPathPolicy.decide(
        source_content=BODY,
        passthrough=_signals(measured_field_gap=False),
        passthrough_max_chars=4_000,
    )
    assert decision.skip_llm is True
    assert decision.reason == "passthrough_verbatim"


def test_a_document_scope_gap_becomes_the_flag() -> None:
    signals = _passthrough_signals(
        BODY,
        task_input=_task(missing=("ИНН",), scope="document"),
        task_kind="knowledge_request",
        worker_confidence=0.9,
    )
    assert signals.measured_field_gap is True


def test_a_partial_read_scope_gap_becomes_the_flag() -> None:
    signals = _passthrough_signals(
        BODY,
        task_input=_task(missing=("ИНН",), scope="partial_read"),
        task_kind="knowledge_request",
        worker_confidence=0.9,
    )
    assert signals.measured_field_gap is True


def test_a_coverage_scope_gap_does_not_become_the_flag() -> None:
    signals = _passthrough_signals(
        BODY,
        task_input=_task(missing=("ИНН",), scope="coverage"),
        task_kind="knowledge_request",
        worker_confidence=0.9,
    )
    assert signals.measured_field_gap is False


def test_the_fast_path_hands_the_turn_to_the_formatter_llm() -> None:
    result = try_formatter_fast_path(
        task_input=_task(missing=("ИНН",), scope="document"),
        task_kind="knowledge_request",
        selected_strategy="reason_only",
        worker_confidence=0.9,
    )
    assert result is None


def test_the_fast_path_still_emits_when_nothing_is_pending() -> None:
    result = try_formatter_fast_path(
        task_input=_task(),
        task_kind="knowledge_request",
        selected_strategy="reason_only",
        worker_confidence=0.9,
    )
    assert result is not None
