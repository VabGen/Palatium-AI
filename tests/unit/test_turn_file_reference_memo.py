"""Sprint C: one AttachmentReferenceResolver.resolve per ask identity per turn."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from palatium_ai.application.services.attachment_reference_resolver import AttachmentReferenceResolver
from palatium_ai.application.services.turn_file_reference_memo import (
    TurnFileReferenceMemo,
    turn_file_reference_memo,
)
from palatium_ai.domain.attachments.models import Attachment


def _attachment(filename: str, *, thread_id: str = "thread-1", user_id: str = "user-1") -> Attachment:
    return Attachment(
        id=uuid4(),
        user_id=user_id,
        thread_id=thread_id,
        filename=filename,
        mime_type="application/pdf",
        size_bytes=1024,
        blob_key=f"attachments/{uuid4().hex}",
        mode="attach",
        status="ready",
        created_at=datetime.now(UTC),
    )


class _FakeRepository:
    def __init__(self, rows: list[Attachment]) -> None:
        self._rows = rows
        self.calls = 0

    async def list_for_thread(self, thread_id: str, *, user_id: str) -> list[Attachment]:
        self.calls += 1
        return [row for row in self._rows if row.thread_id == thread_id and row.user_id == user_id]


@pytest.mark.asyncio()
async def test_second_resolve_same_hint_reuses_memo_without_registry() -> None:
    repo = _FakeRepository([_attachment("a.pdf"), _attachment("b.pdf")])
    resolver = AttachmentReferenceResolver(repository=repo)

    with turn_file_reference_memo():
        first = await resolver.resolve(user_id="user-1", thread_id="thread-1", hint_text="перечитай файл")
        second = await resolver.resolve(user_id="user-1", thread_id="thread-1", hint_text="перечитай файл")

    assert first.status == "ambiguous"
    assert second.status == first.status
    assert second.reason == first.reason
    assert repo.calls == 1


@pytest.mark.asyncio()
async def test_different_hint_or_all_requested_is_a_new_lookup() -> None:
    repo = _FakeRepository([_attachment("a.pdf"), _attachment("b.pdf")])
    resolver = AttachmentReferenceResolver(repository=repo)

    with turn_file_reference_memo():
        await resolver.resolve(user_id="user-1", thread_id="thread-1", hint_text="файл")
        await resolver.resolve(user_id="user-1", thread_id="thread-1", hint_text="другой ask")
        await resolver.resolve(user_id="user-1", thread_id="thread-1", hint_text="файл", all_requested=True)

    assert repo.calls == 3


@pytest.mark.asyncio()
async def test_without_memo_binding_each_call_hits_registry() -> None:
    repo = _FakeRepository([_attachment("a.pdf"), _attachment("b.pdf")])
    resolver = AttachmentReferenceResolver(repository=repo)

    await resolver.resolve(user_id="user-1", thread_id="thread-1", hint_text="файл")
    await resolver.resolve(user_id="user-1", thread_id="thread-1", hint_text="файл")

    assert repo.calls == 2


def test_memo_key_distinguishes_plurality_and_active_document() -> None:
    a = TurnFileReferenceMemo.key(hint_text="x", all_requested=False)
    b = TurnFileReferenceMemo.key(hint_text="x", all_requested=True)
    c = TurnFileReferenceMemo.key(hint_text="x", all_requested=False, active_document_id="uuid")
    assert a != b
    assert a != c
