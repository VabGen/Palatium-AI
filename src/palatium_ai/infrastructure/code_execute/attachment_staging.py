# src/palatium_ai/infrastructure/code_execute/attachment_staging.py

"""Owner-gated blob copies for sandbox ``/work/in`` (ADR 0029)."""

from __future__ import annotations

import contextlib
import shutil
import tempfile

from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

from palatium_ai.core.logging import get_logger
from palatium_ai.domain.attachments.policies import AttachmentIntakePolicy
from palatium_ai.domain.ports.blob_store import BlobNotFoundError

if TYPE_CHECKING:
    from palatium_ai.domain.ports.attachments import AttachmentRepositoryPort
    from palatium_ai.domain.ports.blob_store import BlobStorePort

logger = get_logger(__name__)

_USABLE = frozenset({"ready", "indexed"})
_MAX_ATTACHMENTS = 5


class CodeExecuteAttachmentStager:
    """Stage owned attachment blobs into a disposable host directory for the runner."""

    def __init__(
        self,
        *,
        repository: AttachmentRepositoryPort,
        blob_store: BlobStorePort,
        staging_root: Path | None = None,
    ) -> None:
        self._repository = repository
        self._blob_store = blob_store
        self._root = staging_root if staging_root is not None else Path(tempfile.gettempdir()) / "palatium-ce-stage"

    def _job_dir(self, job_id: str) -> Path:
        safe = "".join(ch for ch in job_id if ch.isalnum() or ch in {"-", "_"})[:64]
        if not safe:
            msg = "invalid job_id for staging"
            raise ValueError(msg)
        return self._root / safe

    async def assert_owned(
        self,
        *,
        user_id: str,
        attachment_ids: tuple[str, ...],
    ) -> None:
        uid = user_id.strip()
        if not uid:
            msg = "user_id is required"
            raise ValueError(msg)
        ids = tuple(aid.strip() for aid in attachment_ids if aid.strip())
        if len(ids) > _MAX_ATTACHMENTS:
            msg = f"at most {_MAX_ATTACHMENTS} attachments allowed"
            raise ValueError(msg)
        seen: set[str] = set()
        for raw in ids:
            if raw in seen:
                continue
            seen.add(raw)
            try:
                attachment_id = UUID(raw)
            except ValueError as exc:
                msg = "attachment not found or not owned"
                raise ValueError(msg) from exc
            attachment = await self._repository.get(attachment_id, user_id=uid)
            if attachment is None or attachment.status not in _USABLE:
                msg = "attachment not found or not owned"
                raise ValueError(msg)

    async def stage_inputs(
        self,
        *,
        user_id: str,
        attachment_ids: tuple[str, ...],
        job_id: str,
        max_total_bytes: int,
    ) -> tuple[tuple[str, str], ...]:
        await self.assert_owned(user_id=user_id, attachment_ids=attachment_ids)
        uid = user_id.strip()
        ids = tuple(aid.strip() for aid in attachment_ids if aid.strip())
        if not ids:
            return ()
        if max_total_bytes <= 0:
            msg = "max_total_bytes must be positive"
            raise ValueError(msg)

        job_dir = self._job_dir(job_id)
        if job_dir.exists():
            shutil.rmtree(job_dir, ignore_errors=True)
        job_dir.mkdir(parents=True, exist_ok=True)

        staged: list[tuple[str, str]] = []
        used_names: set[str] = set()
        total = 0
        try:
            for raw in ids:
                attachment_id = UUID(raw)
                attachment = await self._repository.get(attachment_id, user_id=uid)
                if attachment is None or attachment.status not in _USABLE:
                    msg = "attachment not found or not owned"
                    raise ValueError(msg)
                try:
                    data = await self._blob_store.read_bytes(attachment.blob_key)
                except BlobNotFoundError as exc:
                    msg = "attachment blob missing"
                    raise ValueError(msg) from exc
                total += len(data)
                if total > max_total_bytes:
                    msg = "staged attachment bytes exceed limit"
                    raise ValueError(msg)
                basename = _unique_basename(
                    attachment.filename,
                    attachment_id=str(attachment_id),
                    used=used_names,
                )
                path = job_dir / basename
                path.write_bytes(data)
                # Owner-only bits for the API host copy; box mounts :ro.
                # Windows may ignore/raise on POSIX modes — best-effort only.
                with contextlib.suppress(OSError):
                    path.chmod(0o400)
                staged.append((basename, str(path.resolve())))
        except Exception:
            shutil.rmtree(job_dir, ignore_errors=True)
            raise

        logger.info(
            "code_execute.attachments_staged",
            job_id=job_id,
            count=len(staged),
            total_bytes=total,
        )
        return tuple(staged)

    async def cleanup(self, *, job_id: str) -> None:
        job_dir = self._job_dir(job_id)
        if not job_dir.exists():
            return
        # Windows: chmod(0o400) marks files read-only and blocks rmtree.
        for path in job_dir.rglob("*"):
            if path.is_file():
                with contextlib.suppress(OSError):
                    path.chmod(0o600)
        shutil.rmtree(job_dir, ignore_errors=True)


def _unique_basename(filename: str, *, attachment_id: str, used: set[str]) -> str:
    safe = AttachmentIntakePolicy.sanitize_filename(filename) or "input.bin"
    if safe in {".", ".."} or "/" in safe or "\\" in safe:
        safe = "input.bin"
    if safe not in used:
        used.add(safe)
        return safe
    stem = Path(safe).stem or "input"
    suffix = Path(safe).suffix
    alt = f"{stem}-{attachment_id[:8]}{suffix}"
    if alt not in used:
        used.add(alt)
        return alt
    n = 2
    while True:
        candidate = f"{stem}-{attachment_id[:8]}-{n}{suffix}"
        if candidate not in used:
            used.add(candidate)
            return candidate
        n += 1
