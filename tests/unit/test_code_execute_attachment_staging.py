# tests/unit/test_code_execute_attachment_staging.py

"""Owner gate + blob copies for /work/in (ADR 0029)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from palatium_ai.domain.attachments.models import Attachment
from palatium_ai.domain.code_execute.hashing import code_sha256
from palatium_ai.infrastructure.blob.in_memory_adapter import InMemoryBlobStore
from palatium_ai.infrastructure.code_execute.attachment_staging import CodeExecuteAttachmentStager
from palatium_ai.infrastructure.code_execute.fake_runner import FakeCodeSandboxRunner
from palatium_ai.infrastructure.mcp.code_execute_tool_ops import code_execute


class _Repo:
    def __init__(self) -> None:
        self.rows: dict = {}

    async def get(self, attachment_id, *, user_id: str):
        row = self.rows.get(attachment_id)
        if row is None or row.user_id != user_id:
            return None
        return row


def _ready_attachment(*, user_id: str, filename: str, blob_key: str, size: int) -> Attachment:
    return Attachment(
        id=uuid4(),
        user_id=user_id,
        thread_id="t-ce",
        filename=filename,
        mime_type="text/plain",
        size_bytes=size,
        blob_key=blob_key,
        mode="attach",
        status="ready",
        created_at=datetime.now(UTC),
    )


@pytest.mark.asyncio()
async def test_stager_copies_owned_blob(tmp_path: Path) -> None:
    repo = _Repo()
    blobs = InMemoryBlobStore()
    data = b"col,a\n1,2\n"
    key = "attachments/ce-1"
    await blobs.write_bytes(key, data, content_type="text/csv")
    att = _ready_attachment(user_id="u1", filename="data.csv", blob_key=key, size=len(data))
    repo.rows[att.id] = att
    stager = CodeExecuteAttachmentStager(repository=repo, blob_store=blobs, staging_root=tmp_path)

    staged = await stager.stage_inputs(
        user_id="u1",
        attachment_ids=(str(att.id),),
        job_id="job-stage-1",
        max_total_bytes=2_097_152,
    )
    assert len(staged) == 1
    name, host = staged[0]
    assert name == "data.csv"
    assert Path(host).read_bytes() == data  # noqa: ASYNC240 — sync assert after await

    await stager.cleanup(job_id="job-stage-1")
    assert not Path(host).exists()  # noqa: ASYNC240 — sync assert after await


@pytest.mark.asyncio()
async def test_stager_denies_foreign_owner(tmp_path: Path) -> None:
    repo = _Repo()
    blobs = InMemoryBlobStore()
    att = _ready_attachment(user_id="owner", filename="x.txt", blob_key="k", size=1)
    repo.rows[att.id] = att
    await blobs.write_bytes("k", b"x", content_type="text/plain")
    stager = CodeExecuteAttachmentStager(repository=repo, blob_store=blobs, staging_root=tmp_path)
    with pytest.raises(ValueError, match="not found or not owned"):
        await stager.assert_owned(user_id="intruder", attachment_ids=(str(att.id),))


@pytest.mark.asyncio()
async def test_mcp_op_stages_then_cleans(tmp_path: Path) -> None:
    repo = _Repo()
    blobs = InMemoryBlobStore()
    data = b"hello-in"
    key = "attachments/ce-mcp"
    await blobs.write_bytes(key, data, content_type="text/plain")
    att = _ready_attachment(user_id="u-mcp", filename="in.txt", blob_key=key, size=len(data))
    repo.rows[att.id] = att
    stager = CodeExecuteAttachmentStager(repository=repo, blob_store=blobs, staging_root=tmp_path)
    runner = FakeCodeSandboxRunner()
    source = 'print("ok")'
    digest = code_sha256(source)
    result = await code_execute(
        runner,
        {
            "user_id": "u-mcp",
            "thread_id": "t1",
            "source_text": source,
            "code_sha256": digest,
            "image_digest": "palatium-code-execute-dev",
            "job_id": "job-mcp-1",
            "attachment_ids_json": f'["{att.id}"]',
        },
        attachment_stager=stager,
    )
    assert result.is_error is False
    assert runner.last_create_kwargs is not None
    binds = (runner.last_create_kwargs.get("host_config") or {}).get("Binds") or []
    assert any("/work/in/in.txt" in str(b) for b in binds)
    assert not (tmp_path / "job-mcp-1").exists()


@pytest.mark.asyncio()
async def test_request_run_requires_gate_when_ids_present() -> None:
    from palatium_ai.application.services.code_execute_service import CodeExecuteService
    from palatium_ai.application.services.hitl_service import HitlService
    from palatium_ai.domain.code_execute.types import CodeExecuteLimits
    from palatium_ai.infrastructure.hitl.memory_store import InMemoryHitlCardStore
    from tests.conftest import make_platform_mcp_registry

    hitl = HitlService(InMemoryHitlCardStore(), signing_secret="unit-test-hitl-hmac-key-32bytes!!")
    service = CodeExecuteService(
        hitl_service=hitl,
        mcp_registry=make_platform_mcp_registry(),
        enabled=True,
        image_digest="palatium-code-execute-dev",
        hitl_ttl_seconds=300,
        limits=CodeExecuteLimits(),
        attachment_gate=None,
    )
    with pytest.raises(ValueError, match="ownership gate"):
        await service.request_run(
            thread_id="t",
            owner_user_id="u",
            org_id="o",
            source_text="print(1)",
            attachment_ids=("11111111-1111-1111-1111-111111111111",),
        )
