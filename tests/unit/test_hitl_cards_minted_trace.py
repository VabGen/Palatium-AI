"""Turn trace says which HITL card was minted and why (P9 6.1 owner decision 7).

The event exists so a missing review card is *measurable*: the grader reads cards off the
answer, and without a trace a zero-card turn is indistinguishable from "the policy never
considered it". These tests pin the two halves of that contract — the counters and the
reason — and the third half that matters for I-compliant logging: the record carries
**counts**, never card text.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from structlog.testing import capture_logs

from palatium_ai.application.services.intent_hitl_flow import IntentHitlFlow
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.content import ContentDocument, DocumentMeta, ParagraphBlock
from palatium_ai.domain.hitl.cards import HITLCardView, HITLOption
from palatium_ai.domain.sessions.models import SessionRecord

_THREAD = "thread-1"
_TASK = "task-1"
_USER = "user-1"

#: The whole field set the trace record is allowed to carry. A new field is a deliberate
#: edit here too, so card text can never drift into the trace by accident.
_TRACE_FIELDS = {
    "event",
    "thread_id",
    "task_id",
    "cards_total",
    "cards_by_purpose",
    "review_card_reason",
    "review_card_minted",
}


def _doc(*, confidence: float = 0.9) -> ContentDocument:
    return ContentDocument(
        schema_version=1,
        locale="ru-RU",
        title="Условия договора",
        blocks=(ParagraphBlock(type="paragraph", text="Срок поставки — 5 рабочих дней."),),
        actions=(),
        meta=DocumentMeta(confidence=confidence, requires_review=False),
    )


def _result(*, requires_review: bool) -> FormatterTaskResult:
    return FormatterTaskResult(
        task_id=_TASK,
        agent_role="formatter",
        status="success",
        confidence=0.72,
        requires_review=requires_review,
        output=_doc(),
    )


class _HitlServiceStub:
    """Mints a review card; a choice card on these turns is a failure, not a fallback."""

    def __init__(self) -> None:
        self.review_calls: list[dict[str, Any]] = []

    async def create_review_card(self, **kwargs: Any) -> HITLCardView:
        self.review_calls.append(kwargs)
        now = datetime(2026, 1, 1, tzinfo=UTC)
        return HITLCardView(
            card_id=f"review-{len(self.review_calls)}",
            thread_id=kwargs["thread_id"],
            task_id=kwargs["task_id"],
            purpose="quality_review",
            title="Проверьте ответ",
            options=(
                HITLOption(
                    action_id="approve",
                    label="Подтвердить",
                    kind="approve",
                    action_token="tok",
                ),
            ),
            risk_score=0.2,
            created_at=now,
            expires_at=now,
        )

    async def create_choice_card(self, **_kwargs: Any) -> HITLCardView:
        msg = "an informational turn must not mint a choice card"
        raise AssertionError(msg)


class _SessionServiceStub:
    async def get_session(self, **_kwargs: Any) -> SessionRecord:
        return SessionRecord(
            id=UUID("11111111-1111-4111-8111-111111111111"),
            thread_id=_THREAD,
            context={},
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
            updated_at=datetime(2026, 1, 1, tzinfo=UTC),
        )


def _flow(hitl: _HitlServiceStub) -> IntentHitlFlow:
    return IntentHitlFlow(
        graph_runner=AsyncMock(),
        session_service=_SessionServiceStub(),  # type: ignore[arg-type]
        hitl_service=hitl,  # type: ignore[arg-type]
        kill_switch=AsyncMock(),
        cost_budget=AsyncMock(),
        process_turn=AsyncMock(),
    )


async def _attach(flow: IntentHitlFlow, *, requires_review: bool) -> list[dict[str, object]]:
    with capture_logs() as logs:
        await flow.attach_hitl_cards(
            _result(requires_review=requires_review),
            thread_id=_THREAD,
            task_id=_TASK,
            selected_strategy="retrieve_then_reason",
            task_kind="analysis",
            user_text="какие условия поставки?",
            user_id=_USER,
            file_reference="none",
        )
    return [dict(entry) for entry in logs]


def _minted(logs: list[dict[str, object]]) -> dict[str, object]:
    entries = [entry for entry in logs if entry.get("event") == "hitl.cards_minted"]
    assert len(entries) == 1, f"exactly one cards_minted record per turn, got {len(entries)}"
    return entries[0]


@pytest.mark.asyncio()
async def test_review_card_turn_reports_one_card_and_its_reason() -> None:
    hitl = _HitlServiceStub()

    logs = await _attach(_flow(hitl), requires_review=True)
    record = _minted(logs)

    assert len(hitl.review_calls) == 1
    assert record["cards_total"] == 1
    assert record["cards_by_purpose"] == {"quality_review": 1}
    assert record["review_card_minted"] is True
    reason = str(record["review_card_reason"] or "")
    assert "review=True" in reason, "the reason must name the review state the plan decided on"


@pytest.mark.asyncio()
async def test_answer_without_review_reports_zero_cards_but_still_a_reason() -> None:
    hitl = _HitlServiceStub()

    logs = await _attach(_flow(hitl), requires_review=False)
    record = _minted(logs)

    assert hitl.review_calls == []
    assert record["cards_total"] == 0
    assert record["cards_by_purpose"] == {}
    assert record["review_card_minted"] is False
    # A zero is only diagnosable together with *why* it is zero (I10: no silent decision).
    assert str(record["review_card_reason"] or "").strip(), "a zero-card turn still explains itself"


@pytest.mark.asyncio()
async def test_trace_carries_counts_only_never_card_text() -> None:
    logs = await _attach(_flow(_HitlServiceStub()), requires_review=True)

    record = _minted(logs)

    assert set(record) - {"log_level"} == _TRACE_FIELDS, "log_level is the capture harness, not the product"
    rendered = repr(record)
    assert "Проверьте ответ" not in rendered, "card title is UI text, not a trace field"
    assert "Срок поставки" not in rendered, "the answer body never reaches the trace"
