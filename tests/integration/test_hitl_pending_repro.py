# tests/integration/test_hitl_pending_repro.py

"""Repro tests for the three pending-mutation defects found in the empty-tables audit.

Plan reference (2026-11-26 diagnostics, "Дальше, без изменения кода"):
* (a) an approved off-graph card whose service is not wired must fail visibly instead of
  closing the card silently — ``HitlRespondFacade._resolve_pending_mutation`` returned
  ``None`` and ``respond`` produced a resolved card with no mutation.
* (b) a pending payload must not be deleted before ``outcome.is_error`` is checked, so a
  retry after an MCP failure is possible.
* (c) an attachment pending payload must live at least as long as the card plus the
  escalation window, otherwise the manager approve path has nothing to execute.

(b) is fixed: the ``is_error`` guard now precedes the delete in every off-graph service, so
the second approve reaches the same MCP failure instead of "pending payload missing". The
ordering is pinned structurally in ``tests/unit/test_hitl_pending_retry_ordering.py``;
this file keeps the end-to-end repro that motivated it. (a) and (c) run green.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from palatium_ai.application.services import (
    attachment_service as attachments,
    document_ingest_service as documents,
)
from palatium_ai.application.services.hitl_respond_facade import HitlRespondFacade
from palatium_ai.application.services.hitl_service import HitlService
from palatium_ai.domain.hitl.cards import HITLResolveRequest, clamp_ttl_seconds, required_pending_ttl
from palatium_ai.infrastructure.hitl.memory_store import InMemoryHitlCardStore

_ACTOR = "user-repro"
_ORG = "org-repro"
_SECRET = "unit-test-hitl-hmac-key-32bytes!!"
#: ``bootstrap._HITL_SWEEP_INTERVAL_SECONDS`` — the grace before an expired card is escalated.
_SWEEP_WINDOW_SECONDS = 60


def _approve(card: object) -> HITLResolveRequest:
    option = next(opt for opt in card.options if opt.action_id == "approve")  # type: ignore[attr-defined]
    return HITLResolveRequest(
        action_id="approve",
        action_token=option.action_token,
        idempotency_key="repro-off-graph-approve",
    )


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_off_graph_approve_without_mutation_service_is_visible() -> None:
    """Plan item 2(a): a missing service is an error, and the card stays pending."""
    hitl = HitlService(InMemoryHitlCardStore(), signing_secret=_SECRET)
    facade = HitlRespondFacade(hitl_service=hitl, intent_service=AsyncMock())

    card = await hitl.create_tool_approval_card(
        thread_id="thread-repro",
        task_id="att-index-000000000001",
        server_name="platform",
        tool_name="ingest_document",
        side_effect="write",
        risk_score=0.85,
        argument_preview="attachment=repro; chunks=2",
        owner_user_id=_ACTOR,
        org_id=_ORG,
        ttl_seconds=5 * 60,
    )

    with pytest.raises((RuntimeError, ValueError)):
        await facade.respond(
            card.card_id,
            _approve(card),
            actor_subject=_ACTOR,
            actor_org_id=_ORG,
            is_admin=False,
        )

    stored = await hitl.get_card(card.card_id)
    assert stored is not None
    assert stored.status == "pending", (
        f"card closed as {stored.status!r}/{stored.resolved_action_id!r} although no mutation service executed"
    )


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_retry_after_mcp_failure_still_has_pending_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    """Plan item 2(b): the payload survives a failed MCP call."""
    from palatium_ai.domain.mcp.models import MCPToolResult
    from tests.conftest import make_document_ingest_stack

    ingest, _knowledge, _hitl, _handler = make_document_ingest_stack()

    async def _failing_call(*_args: object, **_kwargs: object) -> MCPToolResult:
        return MCPToolResult(
            content=[{"type": "text", "text": "ingest_document failed (repro)"}],
            is_error=True,
        )

    monkeypatch.setattr(
        "palatium_ai.application.services.document_ingest_service.call_mcp_tool",
        _failing_call,
    )

    await ingest.prepare_chunks(  # type: ignore[attr-defined]
        task_id="prep-repro",
        thread_id="thread-repro",
        raw_text="Пароли ротируются каждые 90 дней. MFA обязательна для администраторов.",
    )
    card = await ingest.request_commit(  # type: ignore[attr-defined]
        prepare_task_id="prep-repro",
        owner_user_id=_ACTOR,
        org_id=_ORG,
    )

    with pytest.raises(RuntimeError, match="ingest_document MCP call failed"):
        await ingest.execute_after_approval(task_id=card.task_id)  # type: ignore[attr-defined]

    # A second approve must reach the same failure, not "pending payload missing".
    with pytest.raises(RuntimeError, match="ingest_document MCP call failed"):
        await ingest.execute_after_approval(task_id=card.task_id)  # type: ignore[attr-defined]


@pytest.mark.integration()
def test_attachment_pending_payload_outlives_card_and_escalation() -> None:
    """Plan item 2(c): payload TTL >= card TTL + sweep grace + escalation TTL."""
    card_ttl = attachments._CARD_TTL_SECONDS  # type: ignore[attr-defined]
    # The card keeps its 5-minute window: the fix must extend the payload, not the card.
    assert card_ttl == 5 * 60
    assert required_pending_ttl(card_ttl) <= attachments._PENDING_TTL_SECONDS


def test_document_ingest_pending_payload_outlives_card_and_escalation() -> None:
    """Control for plan 2(c): the document path already satisfies the same rule."""
    card_ttl = documents._CARD_TTL_SECONDS  # type: ignore[attr-defined]
    assert card_ttl == 5 * 60
    assert required_pending_ttl(card_ttl) <= documents._PENDING_TTL_SECONDS


def test_required_pending_ttl_is_the_same_rule_for_every_service() -> None:
    """The shared policy: card + sweep grace + manager escalation, clamped card TTL."""
    assert required_pending_ttl(5 * 60) == 5 * 60 + _SWEEP_WINDOW_SECONDS + clamp_ttl_seconds(None)
    # Card TTL can never push the payload below the five-minute floor.
    assert required_pending_ttl(0) == 5 * 60 + _SWEEP_WINDOW_SECONDS + clamp_ttl_seconds(None)
