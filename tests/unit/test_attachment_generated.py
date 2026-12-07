# tests/unit/test_attachment_generated.py

"""Generated exports as attachments (ADR-0040).

A downloaded answer file used to live only in the browser, so the thread's file
list could not show it and a reload forgot it. These tests pin the replacement
contract: the row is created by the server, it is honest about its provenance,
it never pretends to have been through the untrusted-bytes pipeline, and a repeat
download does not duplicate it.
"""

from __future__ import annotations

import hashlib

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from pydantic import ValidationError

from palatium_ai.application.services.attachment_pipeline import AttachmentPipeline
from palatium_ai.application.services.attachment_service import AttachmentService
from palatium_ai.domain.attachments import (
    DEFAULT_ATTACHMENT_LIMITS,
    Attachment,
    AttachmentIntakeRejectedError,
    AttachmentThreadRequiredError,
)
from palatium_ai.domain.ports.document_parser import ParsedDocument, ParsedPage
from palatium_ai.domain.ports.scanner import ScanVerdict
from palatium_ai.infrastructure.blob.in_memory_adapter import InMemoryBlobStore

pytestmark = pytest.mark.asyncio

_USER = "user-a"
_THREAD = "thread-1"
_PDF = b"%PDF-1.7 rendered answer"
_DOCX = b"PK\x03\x04 rendered answer"


class _FakeAttachmentRepository:
    """Dict-backed ``AttachmentRepositoryPort``; reads stay user-scoped like the adapter."""

    def __init__(self) -> None:
        self.rows: dict[object, Attachment] = {}

    async def create(self, attachment: Attachment) -> Attachment:
        self.rows[attachment.id] = attachment
        return attachment

    async def save(self, attachment: Attachment) -> Attachment:
        self.rows[attachment.id] = attachment
        return attachment

    async def get(self, attachment_id: object, *, user_id: str) -> Attachment | None:
        row = self.rows.get(attachment_id)
        return row if row is not None and row.user_id == user_id else None

    async def list_for_thread(self, thread_id: str, *, user_id: str) -> list[Attachment]:
        rows = [row for row in self.rows.values() if row.thread_id == thread_id and row.user_id == user_id]
        return sorted(rows, key=lambda row: row.created_at, reverse=True)


class _CountingScanner:
    """Records calls: a generated file must never be re-scanned (ADR-0040 §2)."""

    def __init__(self) -> None:
        self.calls = 0

    async def scan(self, data: bytes, *, filename: str) -> ScanVerdict:
        self.calls += 1
        return ScanVerdict(clean=True, engine="fake-av")

    def supports_media_type(self, mime_type: str) -> bool:
        return True


class _CountingParser:
    def __init__(self) -> None:
        self.calls = 0

    def supports(self, mime_type: str) -> bool:
        return True

    async def parse(self, data: bytes, *, mime_type: str, filename: str) -> ParsedDocument:
        self.calls += 1
        return ParsedDocument(pages=(ParsedPage(number=1, text="ignored"),))


def _stack() -> tuple[AttachmentService, InMemoryBlobStore, _FakeAttachmentRepository, _CountingScanner, _CountingParser]:
    blob = InMemoryBlobStore()
    repository = _FakeAttachmentRepository()
    scanner = _CountingScanner()
    parser = _CountingParser()
    pipeline = AttachmentPipeline(
        blob_store=blob,
        malware_scanner=scanner,  # type: ignore[arg-type]
        document_parser=parser,  # type: ignore[arg-type]
    )
    service = AttachmentService(
        repository=repository,  # type: ignore[arg-type]
        blob_store=blob,
        pipeline=pipeline,
        limits=DEFAULT_ATTACHMENT_LIMITS,
    )
    return service, blob, repository, scanner, parser


async def test_register_generated_persists_a_ready_thread_attachment() -> None:
    service, blob, repository, _, _ = _stack()

    row = await service.register_generated(
        user_id=_USER,
        thread_id=_THREAD,
        filename="Возражения.pdf",
        mime_type="application/pdf",
        data=_PDF,
        source_task_id="fmt-123",
    )

    assert row.origin == "generated"
    assert row.mode == "attach"
    assert row.status == "ready"
    assert row.source_task_id == "fmt-123"
    assert row.thread_id == _THREAD
    assert row.size_bytes == len(_PDF)
    assert row.content_sha256 == hashlib.sha256(_PDF).hexdigest()
    assert await blob.exists(row.blob_key), "a ready row must point at stored bytes"
    assert repository.rows[row.id] == row
    # Same TTL as an attach upload: the reclaim sweep needs no new rule.
    assert row.expires_at is not None
    remaining = row.expires_at - datetime.now(UTC)
    assert remaining.total_seconds() > DEFAULT_ATTACHMENT_LIMITS.attach_ttl_seconds - 60


async def test_generated_registration_skips_the_untrusted_bytes_pipeline() -> None:
    """The renderer output is ours; scanning it would only re-read what we wrote."""
    service, _, _, scanner, parser = _stack()

    await service.register_generated(
        user_id=_USER,
        thread_id=_THREAD,
        filename="answer.pdf",
        mime_type="application/pdf",
        data=_PDF,
        source_task_id="fmt-1",
    )

    assert scanner.calls == 0
    assert parser.calls == 0


async def test_same_bytes_and_task_are_registered_once() -> None:
    service, _, repository, _, _ = _stack()
    kwargs = {
        "user_id": _USER,
        "thread_id": _THREAD,
        "filename": "answer.pdf",
        "mime_type": "application/pdf",
        "source_task_id": "fmt-1",
    }

    first = await service.register_generated(data=_PDF, **kwargs)  # type: ignore[arg-type]
    second = await service.register_generated(data=_PDF, **kwargs)  # type: ignore[arg-type]

    assert second.id == first.id
    assert len(repository.rows) == 1


async def test_same_bytes_from_a_different_answer_stay_separate() -> None:
    """Two turns can render byte-identical files; they belong to their own task."""
    service, _, repository, _, _ = _stack()

    first = await service.register_generated(
        user_id=_USER,
        thread_id=_THREAD,
        filename="answer.pdf",
        mime_type="application/pdf",
        data=_PDF,
        source_task_id="fmt-1",
    )
    second = await service.register_generated(
        user_id=_USER,
        thread_id=_THREAD,
        filename="answer.pdf",
        mime_type="application/pdf",
        data=_PDF,
        source_task_id="fmt-2",
    )

    assert second.id != first.id
    assert len(repository.rows) == 2


async def test_pdf_and_docx_of_one_answer_are_two_files() -> None:
    service, _, repository, _, _ = _stack()

    await service.register_generated(
        user_id=_USER,
        thread_id=_THREAD,
        filename="answer.pdf",
        mime_type="application/pdf",
        data=_PDF,
        source_task_id="fmt-1",
    )
    await service.register_generated(
        user_id=_USER,
        thread_id=_THREAD,
        filename="answer.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        data=_DOCX,
        source_task_id="fmt-1",
    )

    assert len(repository.rows) == 2


async def test_register_generated_requires_a_thread() -> None:
    service, _blob, repository, _, _ = _stack()

    with pytest.raises(AttachmentThreadRequiredError):
        await service.register_generated(
            user_id=_USER,
            thread_id="   ",
            filename="answer.pdf",
            mime_type="application/pdf",
            data=_PDF,
        )

    assert repository.rows == {}


async def test_register_generated_reuses_the_intake_shape_rules() -> None:
    """One policy, not a weaker second one: a mismatched extension is still refused."""
    service, _blob, repository, _, _ = _stack()

    with pytest.raises(AttachmentIntakeRejectedError) as excinfo:
        await service.register_generated(
            user_id=_USER,
            thread_id=_THREAD,
            filename="answer.docx",
            mime_type="application/pdf",
            data=_PDF,
        )

    assert excinfo.value.reason == "extension_mismatch"
    assert repository.rows == {}


async def test_register_generated_refuses_an_empty_document() -> None:
    service, _, repository, _, _ = _stack()

    with pytest.raises(AttachmentIntakeRejectedError) as excinfo:
        await service.register_generated(
            user_id=_USER,
            thread_id=_THREAD,
            filename="answer.pdf",
            mime_type="application/pdf",
            data=b"",
        )

    assert excinfo.value.reason == "size_invalid"
    assert repository.rows == {}


async def test_generated_origin_cannot_be_indexed_into_knowledge() -> None:
    """Indexing a rendered file is a separate HITL flow, not a side effect of export."""
    with pytest.raises(ValidationError):
        Attachment(
            id=uuid4(),
            user_id=_USER,
            thread_id=_THREAD,
            filename="answer.pdf",
            mime_type="application/pdf",
            size_bytes=len(_PDF),
            blob_key="attachments/x",
            mode="index",
            origin="generated",
            status="ready",
            created_at=datetime.now(UTC),
        )
