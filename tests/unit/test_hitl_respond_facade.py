"""Wave 8: HITL respond facade orchestration (presentation logic in application layer)."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock

import pytest

from palatium_ai.application.services.hitl_respond_facade import (
    HitlPendingMutationUnavailableError,
    HitlRespondFacade,
)
from palatium_ai.application.services.intent_turn_helpers import FinalizedTurn
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.content import ContentDocument, DocumentMeta, DocumentRevision, HeadingBlock
from palatium_ai.domain.hitl.cards import HITLCardView, HITLOption, HITLResolveRequest, HITLResolveResult


def _card(*, purpose: str = "mcp_tool_approval") -> HITLCardView:
    now = datetime(2099, 1, 1, tzinfo=UTC)
    return HITLCardView(
        card_id="card-1",
        thread_id="th-1",
        task_id="task-1",
        purpose=purpose,  # type: ignore[arg-type]
        title="Approve MCP",
        body=None,
        options=(
            HITLOption(
                action_id="approve",
                label="Approve",
                kind="custom",
                style="primary",
                action_token="t" * 32,
            ),
        ),
        risk_score=0.8,
        status="pending",
        created_at=now,
        expires_at=now,
        owner_user_id="user-1",
        org_id="org-1",
    )


def _resolve_result(card: HITLCardView, *, replayed: bool = False) -> HITLResolveResult:
    return HITLResolveResult(card=card, replayed=replayed, message="ok")


def _formatter_result() -> FormatterTaskResult:
    doc = ContentDocument(
        schema_version=1,
        locale="ru-RU",
        title="Done",
        blocks=(HeadingBlock(type="heading", level=2, text="Done", icon=None),),
        actions=(),
        meta=DocumentMeta(confidence=0.9, requires_review=False, source_refs=()),
    )
    return FormatterTaskResult(
        task_id="task-1",
        agent_role="formatter",
        status="success",
        confidence=0.9,
        requires_review=False,
        output=doc,
    )


def _revision() -> DocumentRevision:
    return DocumentRevision(
        revision_of="b" * 32,
        changed_blocks=("fedcba9876543210",),
        changed_block_indices=(0,),
        removed_blocks=("0123456789abcdef",),
        unchanged_blocks=0,
    )


@pytest.mark.asyncio()
async def test_choice_resume_returns_the_diff_with_the_document() -> None:
    """A choice resume is an ordinary turn: its diff must survive the envelope.

    The client replaces the document from ``resumed``; without ``revision`` beside it the
    marks would appear only on the next hydrate.
    """
    card = _card(purpose="user_choice")
    hitl = AsyncMock()
    hitl.resolve.return_value = _resolve_result(card, replayed=False)
    hitl.get_card.return_value = card
    turn = FinalizedTurn(result=_formatter_result(), revision=_revision())
    intent = AsyncMock()
    intent.process_hitl_choice = AsyncMock(return_value=turn)
    facade = HitlRespondFacade(hitl_service=hitl, intent_service=intent)

    outcome = await facade.respond(
        "card-1",
        HITLResolveRequest(action_id="topic", action_token="t" * 32, idempotency_key="idem-choice-rev"),
        actor_subject="user-1",
        actor_org_id="org-1",
        is_admin=False,
    )

    assert outcome.resumed is turn.result
    assert outcome.revision is turn.revision
    assert outcome.revision is not None
    assert outcome.revision.changed_block_indices == (0,)


@pytest.mark.asyncio()
async def test_respond_skips_resume_when_replayed() -> None:
    card = _card()
    hitl = AsyncMock()
    hitl.resolve.return_value = _resolve_result(card, replayed=True)
    hitl.get_card.return_value = card
    intent = AsyncMock()
    intent.resume_after_tool_approval = AsyncMock()
    facade = HitlRespondFacade(hitl_service=hitl, intent_service=intent)

    body = HITLResolveRequest(action_id="approve", action_token="t" * 32, idempotency_key="idem-1234")
    outcome = await facade.respond(
        "card-1",
        body,
        actor_subject="user-1",
        actor_org_id="org-1",
        is_admin=False,
    )

    assert outcome.resolve.replayed is True
    assert outcome.resumed is None
    intent.resume_after_tool_approval.assert_not_awaited()


@pytest.mark.asyncio()
async def test_respond_doc_ingest_skips_graph_resume() -> None:
    card = _card(purpose="mcp_tool_approval")
    card = card.model_copy(update={"task_id": "doc-ingest-abc123"})
    hitl = AsyncMock()
    hitl.resolve.return_value = _resolve_result(card, replayed=False)
    hitl.get_card.return_value = card
    intent = AsyncMock()
    intent.resume_after_tool_approval = AsyncMock()
    document_ingest = AsyncMock()
    document_ingest.execute_after_approval = AsyncMock(return_value={"chunk_count": 2})
    facade = HitlRespondFacade(
        hitl_service=hitl,
        intent_service=intent,
        document_ingest_service=document_ingest,
    )

    body = HITLResolveRequest(action_id="approve", action_token="t" * 32, idempotency_key="idem-doc")
    outcome = await facade.respond(
        "card-1",
        body,
        actor_subject="user-1",
        actor_org_id="org-1",
        is_admin=False,
    )

    assert outcome.resumed is None
    intent.resume_after_tool_approval.assert_not_awaited()
    document_ingest.execute_after_approval.assert_awaited_once_with(task_id="doc-ingest-abc123")


@pytest.mark.asyncio()
async def test_respond_mem_save_skips_graph_resume() -> None:
    card = _card(purpose="mcp_tool_approval")
    card = card.model_copy(update={"task_id": "mem-save-abc123"})
    hitl = AsyncMock()
    hitl.resolve.return_value = _resolve_result(card, replayed=False)
    hitl.get_card.return_value = card
    intent = AsyncMock()
    intent.resume_after_tool_approval = AsyncMock()
    memory_save = AsyncMock()
    memory_save.execute_after_approval = AsyncMock(return_value={"entry_key": "pref"})
    facade = HitlRespondFacade(
        hitl_service=hitl,
        intent_service=intent,
        memory_save_service=memory_save,
    )

    body = HITLResolveRequest(action_id="approve", action_token="t" * 32, idempotency_key="idem-mem")
    outcome = await facade.respond(
        "card-1",
        body,
        actor_subject="user-1",
        actor_org_id="org-1",
        is_admin=False,
    )

    assert outcome.resumed is not None
    assert outcome.resumed.output is not None
    # The card was English, so the confirmation is English: one locale for the whole exchange
    # (the old table answered «Запись сохранена в память.» on an English card).
    assert outcome.resumed.output.preview_text() == "The entry is saved to memory."
    intent.resume_after_tool_approval.assert_not_awaited()
    memory_save.execute_after_approval.assert_awaited_once_with(task_id="mem-save-abc123")


@pytest.mark.asyncio()
async def test_respond_mem_forget_skips_graph_resume() -> None:
    card = _card(purpose="mcp_tool_approval")
    card = card.model_copy(update={"task_id": "mem-forget-abc123"})
    hitl = AsyncMock()
    hitl.resolve.return_value = _resolve_result(card, replayed=False)
    hitl.get_card.return_value = card
    intent = AsyncMock()
    intent.resume_after_tool_approval = AsyncMock()
    memory_forget = AsyncMock()
    memory_forget.execute_after_approval = AsyncMock(return_value={"entry_key": "pref"})
    facade = HitlRespondFacade(
        hitl_service=hitl,
        intent_service=intent,
        memory_forget_service=memory_forget,
    )

    body = HITLResolveRequest(action_id="approve", action_token="t" * 32, idempotency_key="idem-mem-forget")
    outcome = await facade.respond(
        "card-1",
        body,
        actor_subject="user-1",
        actor_org_id="org-1",
        is_admin=False,
    )

    assert outcome.resumed is not None
    assert outcome.resumed.output is not None
    assert outcome.resumed.output.preview_text() == "The entry is removed from memory."
    intent.resume_after_tool_approval.assert_not_awaited()
    memory_forget.execute_after_approval.assert_awaited_once_with(task_id="mem-forget-abc123")


@pytest.mark.asyncio()
async def test_respond_mem_extract_skips_graph_resume() -> None:
    card = _card(purpose="mcp_tool_approval")
    card = card.model_copy(update={"task_id": "mem-extract-abc123"})
    hitl = AsyncMock()
    hitl.resolve.return_value = _resolve_result(card, replayed=False)
    hitl.get_card.return_value = card
    intent = AsyncMock()
    intent.resume_after_tool_approval = AsyncMock()
    memory_consolidate = AsyncMock()
    memory_consolidate.execute_after_approval = AsyncMock(return_value={"thread_id": "th-1"})
    facade = HitlRespondFacade(
        hitl_service=hitl,
        intent_service=intent,
        memory_consolidate_service=memory_consolidate,
    )

    body = HITLResolveRequest(action_id="approve", action_token="t" * 32, idempotency_key="idem-mem-extract")
    outcome = await facade.respond(
        "card-1",
        body,
        actor_subject="user-1",
        actor_org_id="org-1",
        is_admin=False,
    )

    assert outcome.resumed is not None
    assert outcome.resumed.output is not None
    assert outcome.resumed.output.preview_text() == "Fact extraction from this conversation is queued."
    intent.resume_after_tool_approval.assert_not_awaited()
    memory_consolidate.execute_after_approval.assert_awaited_once_with(task_id="mem-extract-abc123")


@pytest.mark.asyncio()
async def test_respond_attachment_index_approve_skips_graph_resume() -> None:
    """Approving an attachment index card performs the write off-graph (020)."""
    card = _card(purpose="mcp_tool_approval")
    card = card.model_copy(update={"task_id": "att-index-abc123"})
    hitl = AsyncMock()
    hitl.resolve.return_value = _resolve_result(card, replayed=False)
    hitl.get_card.return_value = card
    intent = AsyncMock()
    intent.resume_after_tool_approval = AsyncMock()
    attachment_index = AsyncMock()
    attachment_index.execute_after_approval = AsyncMock()
    attachment_index.discard_pending = AsyncMock()
    facade = HitlRespondFacade(
        hitl_service=hitl,
        intent_service=intent,
        attachment_index_service=attachment_index,
    )

    body = HITLResolveRequest(action_id="approve", action_token="t" * 32, idempotency_key="idem-att-index")
    outcome = await facade.respond(
        "card-1",
        body,
        actor_subject="user-1",
        actor_org_id="org-1",
        is_admin=False,
    )

    assert outcome.resumed is None
    intent.resume_after_tool_approval.assert_not_awaited()
    attachment_index.execute_after_approval.assert_awaited_once_with(task_id="att-index-abc123")
    attachment_index.discard_pending.assert_not_awaited()


@pytest.mark.asyncio()
async def test_respond_attachment_index_reject_discards_without_writing() -> None:
    """Rejecting must drop the parked chunks and never touch the knowledge base."""
    card = _card(purpose="mcp_tool_approval")
    card = card.model_copy(update={"task_id": "att-index-abc123"})
    hitl = AsyncMock()
    hitl.resolve.return_value = _resolve_result(card, replayed=False)
    hitl.get_card.return_value = card
    intent = AsyncMock()
    intent.resume_after_tool_approval = AsyncMock()
    attachment_index = AsyncMock()
    attachment_index.execute_after_approval = AsyncMock()
    attachment_index.discard_pending = AsyncMock()
    facade = HitlRespondFacade(
        hitl_service=hitl,
        intent_service=intent,
        attachment_index_service=attachment_index,
    )

    body = HITLResolveRequest(action_id="reject", action_token="t" * 32, idempotency_key="idem-att-index-rej")
    outcome = await facade.respond(
        "card-1",
        body,
        actor_subject="user-1",
        actor_org_id="org-1",
        is_admin=False,
    )

    assert outcome.resumed is None
    intent.resume_after_tool_approval.assert_not_awaited()
    attachment_index.execute_after_approval.assert_not_awaited()
    attachment_index.discard_pending.assert_awaited_once_with(task_id="att-index-abc123")


@pytest.mark.asyncio()
async def test_respond_attachment_analyze_approve_returns_summary_document() -> None:
    """Off-graph analyze must surface summary in chat after HITL approve."""
    card = _card(purpose="mcp_tool_approval")
    card = card.model_copy(update={"task_id": "att-analyze-abc123"})
    hitl = AsyncMock()
    hitl.resolve.return_value = _resolve_result(card, replayed=False)
    hitl.get_card.return_value = card
    intent = AsyncMock()
    intent.resume_after_tool_approval = AsyncMock()
    attachment = AsyncMock()
    attachment.execute_after_approval = AsyncMock(return_value={"summary": "Строк: 12; столбцов: 3", "tables_json": "[]"})
    facade = HitlRespondFacade(
        hitl_service=hitl,
        intent_service=intent,
        attachment_index_service=attachment,
    )

    body = HITLResolveRequest(action_id="approve", action_token="t" * 32, idempotency_key="idem-att-analyze")
    outcome = await facade.respond(
        "card-1",
        body,
        actor_subject="user-1",
        actor_org_id="org-1",
        is_admin=False,
    )

    assert outcome.resumed is not None
    assert outcome.resumed.output is not None
    assert "Строк: 12" in outcome.resumed.output.preview_text()
    intent.resume_after_tool_approval.assert_not_awaited()
    attachment.execute_after_approval.assert_awaited_once_with(task_id="att-analyze-abc123")


@pytest.mark.asyncio()
async def test_respond_resumes_mcp_tool_approval() -> None:
    card = _card()
    hitl = AsyncMock()
    hitl.resolve.return_value = _resolve_result(card, replayed=False)
    hitl.get_card.return_value = card
    resumed = _formatter_result()
    intent = AsyncMock()
    intent.resume_after_tool_approval = AsyncMock(return_value=FinalizedTurn(result=resumed))
    facade = HitlRespondFacade(hitl_service=hitl, intent_service=intent)

    body = HITLResolveRequest(action_id="approve", action_token="t" * 32, idempotency_key="idem-5678")
    outcome = await facade.respond(
        "card-1",
        body,
        actor_subject="user-1",
        actor_org_id="org-1",
        is_admin=False,
    )

    assert outcome.resumed is resumed
    assert outcome.revision is None
    intent.resume_after_tool_approval.assert_awaited_once_with(
        thread_id="th-1",
        task_id="task-1",
        action_id="approve",
        card_id="card-1",
        user_id="user-1",
        org_id="org-1",
        is_admin=False,
    )


# --- Off-graph approve preflight (plan 2(a)) -------------------------------------------


def _off_graph_card(*, status: str = "pending") -> HITLCardView:
    return _card().model_copy(update={"task_id": "att-index-abc123", "status": status})


@pytest.mark.asyncio()
async def test_off_graph_approve_without_service_fails_before_resolve() -> None:
    """A missing mutation service must not close the card: resolve is never called."""
    card = _off_graph_card()
    hitl = AsyncMock()
    hitl.get_card = AsyncMock(return_value=card)
    intent = AsyncMock()
    facade = HitlRespondFacade(hitl_service=hitl, intent_service=intent)

    with pytest.raises(HitlPendingMutationUnavailableError, match="att-index-abc123"):
        await facade.respond(
            "card-1",
            HITLResolveRequest(action_id="approve", action_token="t" * 32, idempotency_key="idem-off-graph"),
            actor_subject="user-1",
            actor_org_id="org-1",
            is_admin=False,
        )

    hitl.resolve.assert_not_awaited()
    hitl.resolve_escalated.assert_not_awaited()
    intent.resume_after_tool_approval.assert_not_awaited()


@pytest.mark.asyncio()
async def test_off_graph_approve_with_service_missing_executor_fails() -> None:
    """A service object without ``execute_after_approval`` is as good as no service."""
    card = _off_graph_card()
    hitl = AsyncMock()
    hitl.get_card = AsyncMock(return_value=card)
    facade = HitlRespondFacade(
        hitl_service=hitl,
        intent_service=AsyncMock(),
        attachment_index_service=Mock(spec_set=[]),  # type: ignore[arg-type]
    )

    with pytest.raises(HitlPendingMutationUnavailableError):
        await facade.respond(
            "card-1",
            HITLResolveRequest(action_id="approve", action_token="t" * 32, idempotency_key="idem-no-exec"),
            actor_subject="user-1",
            actor_org_id="org-1",
            is_admin=False,
        )
    hitl.resolve.assert_not_awaited()


@pytest.mark.asyncio()
async def test_off_graph_reject_without_service_still_resolves() -> None:
    """Reject writes nothing: it stays available even when the service is not wired."""
    card = _off_graph_card()
    resolved = card.model_copy(update={"status": "resolved", "resolved_action_id": "reject"})
    hitl = AsyncMock()
    hitl.get_card = AsyncMock(return_value=card)
    hitl.resolve = AsyncMock(return_value=_resolve_result(resolved))
    facade = HitlRespondFacade(hitl_service=hitl, intent_service=AsyncMock())

    outcome = await facade.respond(
        "card-1",
        HITLResolveRequest(action_id="reject", action_token="t" * 32, idempotency_key="idem-off-graph-rej"),
        actor_subject="user-1",
        actor_org_id="org-1",
        is_admin=False,
    )

    assert outcome.resolve.card.status == "resolved"
    hitl.resolve.assert_awaited_once()


@pytest.mark.asyncio()
async def test_replayed_off_graph_approve_is_not_blocked_by_preflight() -> None:
    """An already resolved card is a replay: resolve() owns the idempotent answer."""
    card = _off_graph_card(status="resolved")
    hitl = AsyncMock()
    hitl.get_card = AsyncMock(return_value=card)
    hitl.resolve = AsyncMock(return_value=_resolve_result(card, replayed=True))
    facade = HitlRespondFacade(hitl_service=hitl, intent_service=AsyncMock())

    outcome = await facade.respond(
        "card-1",
        HITLResolveRequest(action_id="approve", action_token="t" * 32, idempotency_key="idem-replayed"),
        actor_subject="user-1",
        actor_org_id="org-1",
        is_admin=False,
    )

    assert outcome.resolve.replayed is True
