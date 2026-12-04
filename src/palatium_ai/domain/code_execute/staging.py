# src/palatium_ai/domain/code_execute/staging.py

"""Ports for owner-gated attachment staging into the sandbox /work/in tree (ADR 0029)."""

from __future__ import annotations

from typing import Protocol


class AttachmentOwnerGate(Protocol):
    """Ensure attachment_ids belong to the requesting user (RLS + explicit predicate)."""

    async def assert_owned(
        self,
        *,
        user_id: str,
        attachment_ids: tuple[str, ...],
    ) -> None:
        """Raise ValueError when any id is missing, not owned, or not usable."""
        ...


class AttachmentStagingPort(AttachmentOwnerGate, Protocol):
    """Copy owned blobs onto host paths for read-only ``/work/in/<name>`` binds."""

    async def stage_inputs(
        self,
        *,
        user_id: str,
        attachment_ids: tuple[str, ...],
        job_id: str,
        max_total_bytes: int,
    ) -> tuple[tuple[str, str], ...]:
        """Return ``(basename, host_path)`` pairs under a per-job staging directory.

        Re-checks ownership. Raises ``ValueError`` on missing/not-owned/not-usable
        ids, unsafe names, or when total bytes exceed ``max_total_bytes``.
        """
        ...

    async def cleanup(self, *, job_id: str) -> None:
        """Best-effort remove the per-job staging directory."""
        ...
