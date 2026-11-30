# tests/unit/test_attachment_read_dedup.py

"""Per-turn attachment read dedup: ``att:read:{id}:{seal}`` (SPEC-002 §5, 070).

The logged defect was three ``attachment_read.ocr_cached`` events with the same char count in
one turn — the same body read and re-parsed once per worker step. These tests pin the memo
that removes the repeats *and* the boundaries that keep it from becoming a stale cache.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from palatium_ai.application.services.attachment_read_memo import (
    READ_MEMO_KEY_PREFIX,
    TurnReadMemo,
    get_attachment_read_memo,
    read_memo_key,
    turn_attachment_read_memo,
)
from palatium_ai.application.services.attachment_read_service import AttachmentReadService
from palatium_ai.domain.attachments import (
    Attachment,
    AttachmentContent,
    AttachmentContentMetadata,
    AttachmentReadRequest,
    AttachmentScanSummary,
)
from palatium_ai.domain.attachments.integrity import content_sha256_hex
from palatium_ai.domain.attachments.policies import DEFAULT_ATTACHMENT_LIMITS
from palatium_ai.domain.ports.document_parser import ParsedPage

_NOW = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
_SEAL = content_sha256_hex(b"%PDF")


class _Repo:
    def __init__(self, row: Attachment) -> None:
        self.row = row

    async def get(self, attachment_id, *, user_id: str):
        if attachment_id != self.row.id or self.row.user_id != user_id:
            return None
        return self.row

    async def update_extraction_state(self, attachment_id, *, user_id: str, **kwargs):
        self.row = self.row.model_copy(update=kwargs)
        return self.row


class _Blob:
    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects = objects
        self.reads: list[str] = []

    async def read_bytes(self, key: str) -> bytes:
        from palatium_ai.domain.ports.blob_store import BlobNotFoundError

        self.reads.append(key)
        if key not in self.objects:
            raise BlobNotFoundError(key)
        return self.objects[key]

    async def write_bytes(self, key: str, data: bytes, *, content_type: str = "") -> None:
        self.objects[key] = data


class _Pipeline:
    def __init__(self, content: AttachmentContent | None) -> None:
        self.content = content
        self.calls = 0

    async def reparse_bytes(self, attachment, data, *, mime_type: str):
        self.calls += 1
        return self.content


def _row(**overrides: object) -> Attachment:
    payload: dict[str, object] = {
        "id": uuid4(),
        "user_id": "owner",
        "thread_id": "t1",
        "filename": "scan.pdf",
        "mime_type": "application/pdf",
        "size_bytes": 1024,
        "blob_key": "attachments/raw",
        "mode": "attach",
        "status": "ready",
        "created_at": _NOW,
    }
    payload.update(overrides)
    return Attachment(**payload)  # type: ignore[arg-type]


def _content(text: str) -> AttachmentContent:
    return AttachmentContent(
        pages=(ParsedPage(number=1, text=text),) if text else (),
        scan=AttachmentScanSummary(action="allow"),
        safe_text=text,
        page_count=1 if text else 0,
        metadata=AttachmentContentMetadata(ocr_engine="tesseract", extraction_source="ocr"),
    )


def _service(row: Attachment, blob: _Blob, pipeline: _Pipeline) -> AttachmentReadService:
    return AttachmentReadService(
        repository=_Repo(row),  # type: ignore[arg-type]
        blob_store=blob,  # type: ignore[arg-type]
        pipeline=pipeline,  # type: ignore[arg-type]
        limits=DEFAULT_ATTACHMENT_LIMITS,
    )


def test_key_shape_is_spec_002_section_5() -> None:
    attachment_id = uuid4()

    assert read_memo_key(attachment_id, _SEAL) == f"{READ_MEMO_KEY_PREFIX}:{attachment_id}:{_SEAL}"


def test_unsealed_row_gets_no_key() -> None:
    """No seal ⇒ content identity unproven ⇒ never reuse what was read (fail-closed)."""
    assert read_memo_key(uuid4(), None) is None
    assert read_memo_key(uuid4(), "   ") is None


def test_memo_is_absent_outside_a_turn() -> None:
    assert get_attachment_read_memo() is None


def test_memo_binding_restores_previous_scope() -> None:
    outer = TurnReadMemo()
    with turn_attachment_read_memo(outer) as bound:
        assert bound is outer
        with turn_attachment_read_memo() as inner:
            assert inner is not outer
            assert get_attachment_read_memo() is inner
        assert get_attachment_read_memo() is outer
    assert get_attachment_read_memo() is None


@pytest.mark.asyncio()
async def test_three_reads_in_one_turn_hit_the_blob_once() -> None:
    row = _row(derived_text_key="attachments/derived.json", content_sha256=_SEAL)
    body = _content("договор на 12 страниц")
    blob = _Blob({row.derived_text_key: body.model_dump_json().encode()})  # type: ignore[index]
    pipeline = _Pipeline(None)
    service = _service(row, blob, pipeline)

    with turn_attachment_read_memo() as memo:
        first = await service.read(AttachmentReadRequest(attachment_id=row.id, user_id="owner"))
        second = await service.read(AttachmentReadRequest(attachment_id=row.id, user_id="owner"))
        third = await service.read(AttachmentReadRequest(attachment_id=row.id, user_id="owner"))
        assert len(memo) == 1

    assert blob.reads == [row.derived_text_key]
    assert pipeline.calls == 0
    assert first.text == second.text == third.text == "договор на 12 страниц"
    # Memo hits are reported as their own outcome, not as another derived-blob hit.
    assert second.ocr_cached is True
    assert second.ocr_applied is False


@pytest.mark.asyncio()
async def test_memo_keeps_each_requests_own_slice() -> None:
    row = _row(derived_text_key="attachments/derived.json", content_sha256=_SEAL)
    text = "0123456789"
    blob = _Blob({row.derived_text_key: _content(text).model_dump_json().encode()})  # type: ignore[index]
    service = _service(row, blob, _Pipeline(None))

    with turn_attachment_read_memo():
        head = await service.read(
            AttachmentReadRequest(attachment_id=row.id, user_id="owner", offset=0, max_chars=4),
        )
        tail = await service.read(
            AttachmentReadRequest(attachment_id=row.id, user_id="owner", offset=6, max_chars=4),
        )

    assert head.text == "0123"
    assert tail.text == "6789"
    assert tail.total_chars == len(text)
    assert len(blob.reads) == 1


@pytest.mark.asyncio()
async def test_force_ocr_bypasses_the_memo() -> None:
    row = _row(derived_text_key="attachments/derived.json", content_sha256=_SEAL)
    blob = _Blob(
        {
            row.derived_text_key: _content("cached").model_dump_json().encode(),
            row.blob_key: b"%PDF",
        },
    )
    pipeline = _Pipeline(_content("fresh ocr"))
    service = _service(row, blob, pipeline)

    with turn_attachment_read_memo():
        await service.read(AttachmentReadRequest(attachment_id=row.id, user_id="owner"))
        forced = await service.read(
            AttachmentReadRequest(attachment_id=row.id, user_id="owner", force_ocr=True),
        )

    assert forced.text == "fresh ocr"
    assert pipeline.calls == 1


@pytest.mark.asyncio()
async def test_new_seal_does_not_reuse_the_previous_body() -> None:
    attachment_id = uuid4()
    first = _content("старая версия")
    second = _content("новая версия")

    memo = TurnReadMemo()
    with turn_attachment_read_memo(memo):
        old_key = read_memo_key(attachment_id, content_sha256_hex(b"v1"))
        new_key = read_memo_key(attachment_id, content_sha256_hex(b"v2"))
        assert old_key is not None
        assert new_key is not None
        memo.store(old_key, first)
        assert new_key not in memo
        memo.store(new_key, second)
        assert memo.peek(new_key) is second
        assert memo.peek(old_key) is first


@pytest.mark.asyncio()
async def test_empty_parse_is_remembered_and_not_retried() -> None:
    """A scan with no text must not re-run OCR on every step of the same turn."""
    row = _row(content_sha256=_SEAL)
    blob = _Blob({row.blob_key: b"%PDF"})
    pipeline = _Pipeline(None)
    service = _service(row, blob, pipeline)

    with turn_attachment_read_memo():
        results = [await service.read(AttachmentReadRequest(attachment_id=row.id, user_id="owner")) for _ in range(3)]

    assert pipeline.calls == 1
    assert blob.reads == [row.blob_key]
    assert all(result.notice is not None and result.text == "" for result in results)


@pytest.mark.asyncio()
async def test_lazy_parse_body_is_memoised_for_the_next_step() -> None:
    row = _row(content_sha256=_SEAL)
    blob = _Blob({row.blob_key: b"%PDF"})
    pipeline = _Pipeline(_content("одна страница"))
    service = _service(row, blob, pipeline)

    with turn_attachment_read_memo():
        first = await service.read(AttachmentReadRequest(attachment_id=row.id, user_id="owner"))
        second = await service.read(AttachmentReadRequest(attachment_id=row.id, user_id="owner"))

    assert first.text == second.text == "одна страница"
    assert pipeline.calls == 1
    assert blob.reads == [row.blob_key]


@pytest.mark.asyncio()
async def test_memo_dies_with_the_turn() -> None:
    """Scope is one turn: the next turn re-reads instead of trusting a process-wide cache."""
    row = _row(derived_text_key="attachments/derived.json", content_sha256=_SEAL)
    blob = _Blob({row.derived_text_key: _content("тело").model_dump_json().encode()})  # type: ignore[index]
    service = _service(row, blob, _Pipeline(None))

    with turn_attachment_read_memo():
        await service.read(AttachmentReadRequest(attachment_id=row.id, user_id="owner"))
    with turn_attachment_read_memo():
        await service.read(AttachmentReadRequest(attachment_id=row.id, user_id="owner"))

    assert len(blob.reads) == 2


@pytest.mark.asyncio()
async def test_unsealed_row_is_read_every_time_even_inside_a_turn() -> None:
    row = _row(derived_text_key="attachments/derived.json")
    blob = _Blob({row.derived_text_key: _content("тело").model_dump_json().encode()})  # type: ignore[index]
    service = _service(row, blob, _Pipeline(None))

    with turn_attachment_read_memo():
        for _ in range(2):
            await service.read(AttachmentReadRequest(attachment_id=row.id, user_id="owner"))

    assert len(blob.reads) == 2


def test_turn_entry_binds_the_memo() -> None:
    """A memo nobody binds is not a memo: both turn entry points must open the scope (SPEC-002 §5)."""
    import inspect

    from palatium_ai.application.services import intent_service

    source = inspect.getsource(intent_service)
    assert source.count("turn_attachment_read_memo()") >= 2
