# src/palatium_ai/domain/attachments/errors.py

"""Typed attachment errors (030.8, 035): use-cases never leak driver exceptions.

Presentation maps these to HTTP codes and, crucially, to a *reason the user can
act on* (too big, wrong type, quarantine) without exposing internals. A refusal
is always typed, never a free-text ``str(exc)`` from a driver.
"""

from __future__ import annotations

from uuid import UUID

from palatium_ai.core.exceptions import PalatiumError
from palatium_ai.domain.attachments.types import AttachmentRejectionReason


class AttachmentError(PalatiumError):
    """Base class for attachment use-case failures."""


class AttachmentIntakeRejectedError(AttachmentError):
    """Intake policy refused the upload before any object or row was created."""

    def __init__(self, reason: AttachmentRejectionReason, *, filename: str = "") -> None:
        self.reason = reason
        self.filename = filename
        message = f"attachment intake refused ({reason})"
        if filename:
            message = f"attachment {filename!r} refused ({reason})"
        super().__init__(message)


class AttachmentThreadRequiredError(AttachmentError):
    """An attach-mode upload arrived without a dialog thread (020).

    ``attach`` rows are reachable only through ``thread_id`` (``list_for_thread`` /
    ``get_many`` / the reference resolver). A row created with ``thread_id=NULL``
    can still be parsed, but no future turn can bind it, so it is dead weight the
    moment it is written. The API schema already requires the id; this error keeps
    the same rule in the use-case layer for any non-HTTP caller (055).
    """

    def __init__(self) -> None:
        super().__init__("thread_id is required for attach mode")


class AttachmentUploadTooLargeError(AttachmentError):
    """A proxied upload body is bigger than the configured intake cap (020).

    Deliberately not an :class:`AttachmentIntakeRejectedError`: the bytes are
    already in flight by the time this is detected, so presentation answers
    ``413`` instead of a ``400`` that would suggest fixing the metadata.
    """

    def __init__(self, attachment_id: UUID, *, size_bytes: int, max_size_bytes: int) -> None:
        self.attachment_id = attachment_id
        self.size_bytes = size_bytes
        self.max_size_bytes = max_size_bytes
        super().__init__(f"attachment {attachment_id} upload is {size_bytes} bytes, over the {max_size_bytes} byte cap")


class AttachmentTooLargeError(AttachmentError):
    """On-demand read refused because the stored object exceeds the size ceiling (035).

    Distinct from :class:`AttachmentUploadTooLargeError` (intake path / HTTP 413):
    this is the ``platform.read_attachment`` fail-closed guard for an existing row.
    """

    def __init__(self, attachment_id: UUID, *, size_bytes: int, max_size_bytes: int) -> None:
        self.attachment_id = attachment_id
        self.size_bytes = size_bytes
        self.max_size_bytes = max_size_bytes
        super().__init__(
            f"attachment {attachment_id} is {size_bytes} bytes, over the {max_size_bytes} byte read ceiling",
        )


class AttachmentNotFoundError(AttachmentError):
    """No attachment visible to the acting user for the given id (060)."""

    def __init__(self, attachment_id: UUID) -> None:
        self.attachment_id = attachment_id
        super().__init__(f"attachment not found: {attachment_id}")


class AttachmentNotUsableError(AttachmentError):
    """The attachment exists but is not in a state that may enter a turn (020)."""

    def __init__(self, attachment_id: UUID, *, state: str) -> None:
        self.attachment_id = attachment_id
        self.state = state
        super().__init__(f"attachment {attachment_id} is not usable (state={state})")


class AttachmentModeMismatchError(AttachmentError):
    """The requested operation does not match the attachment's declared mode."""

    def __init__(self, attachment_id: UUID, *, expected: str, actual: str) -> None:
        self.attachment_id = attachment_id
        self.expected = expected
        self.actual = actual
        super().__init__(f"attachment {attachment_id} mode is {actual}, expected {expected}")


class AttachmentRestoreNotAllowedError(AttachmentError):
    """Quarantine restore is only allowed for injection-detected quarantine (020)."""

    def __init__(self, attachment_id: UUID, *, status: str, rejection_reason: str | None) -> None:
        self.attachment_id = attachment_id
        self.status = status
        self.rejection_reason = rejection_reason
        super().__init__(
            f"attachment {attachment_id} cannot be restored (status={status}, reason={rejection_reason})",
        )


class AttachmentChunkedUploadError(AttachmentError):
    """Resumable upload failed validation or is missing staged parts."""

    def __init__(self, attachment_id: UUID, *, detail: str) -> None:
        self.attachment_id = attachment_id
        self.detail = detail
        super().__init__(f"chunked upload for attachment {attachment_id}: {detail}")


class AttachmentConnectorUnavailableError(AttachmentError):
    """External import source is catalogued but not wired for writes yet (G10)."""

    def __init__(self, *, connector_id: str, reason: str) -> None:
        self.connector_id = connector_id
        self.reason = reason
        super().__init__(f"attachment connector {connector_id!r} unavailable: {reason}")


class AttachmentContentMissingError(AttachmentError):
    """Derived content is absent even though the row claims a ready state.

    This is a data-integrity failure, so it must surface loudly instead of
    silently degrading to an attachment with no body.
    """

    def __init__(self, attachment_id: UUID) -> None:
        self.attachment_id = attachment_id
        super().__init__(f"derived content missing for attachment {attachment_id}")


class AttachmentIntegrityError(AttachmentError):
    """Stored blob bytes no longer match the sealed ``content_sha256`` (020).

    Fail-closed: do not serve or re-parse a tampered object.
    """

    def __init__(self, attachment_id: UUID) -> None:
        self.attachment_id = attachment_id
        super().__init__(f"attachment {attachment_id} failed content integrity check")


class AttachmentPreviewUnsupportedError(AttachmentError):
    """No preview projection is wired for this media type (415, not a refusal).

    PDF and images are rendered by the client from the original bytes; other
    formats without a projector fall back to download rather than to a guess.
    """

    def __init__(self, *, mime_type: str) -> None:
        self.mime_type = mime_type
        super().__init__(f"no preview projection for media type {mime_type!r}")


class AttachmentPreviewFailedError(AttachmentError):
    """The projector could not read the stored bytes (corrupt/encrypted archive).

    Distinct from an unsupported type: the type is known, the file is unreadable,
    and the UI must offer the original download instead of a blank pane.
    """

    def __init__(self, attachment_id: UUID) -> None:
        self.attachment_id = attachment_id
        super().__init__(f"preview projection failed for attachment {attachment_id}")


__all__ = [
    "AttachmentChunkedUploadError",
    "AttachmentConnectorUnavailableError",
    "AttachmentContentMissingError",
    "AttachmentError",
    "AttachmentIntakeRejectedError",
    "AttachmentIntegrityError",
    "AttachmentModeMismatchError",
    "AttachmentNotFoundError",
    "AttachmentNotUsableError",
    "AttachmentPreviewFailedError",
    "AttachmentPreviewUnsupportedError",
    "AttachmentRestoreNotAllowedError",
    "AttachmentThreadRequiredError",
    "AttachmentTooLargeError",
    "AttachmentUploadTooLargeError",
]
