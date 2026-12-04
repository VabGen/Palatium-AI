# src/palatium_ai/application/agents/evals/agent_n/live_attachments.py

"""Stub AttachmentService.build_turn_context for Agent-N.

Attachment cases fence **DocxParser-extracted** text (same path as production
``read_attachment`` after extract), not a raw W1 txt dump. Duck-typed: IntentService
only calls ``build_turn_context``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from palatium_ai.domain.attachments.context import AttachmentContextBlock, AttachmentTurnContext
from palatium_ai.domain.memory.tool_output import wrap_untrusted_tool_output

from .live_mcp import SYNTHETIC_ATTACHMENT_ID

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DEFAULT_DOCX_FILENAME = "Договор_оказания_услуг.docx"


@dataclass(frozen=True, slots=True)
class AgentNStubAttachmentService:
    """In-process fence of the (already extracted) contract body for the attachment id."""

    contract_text: str
    attachment_id: UUID = SYNTHETIC_ATTACHMENT_ID
    filename: str = DEFAULT_DOCX_FILENAME
    mime_type: str = DOCX_MIME

    async def build_turn_context(
        self,
        attachment_ids: Sequence[UUID],
        *,
        thread_id: str,
        user_id: str | None,
    ) -> AttachmentTurnContext:
        _ = thread_id, user_id
        if not attachment_ids:
            return AttachmentTurnContext()
        blocks: list[AttachmentContextBlock] = []
        for attachment_id in attachment_ids:
            if attachment_id != self.attachment_id:
                continue
            # Must match prod fence header ``source=attachment:<uuid>:…`` so
            # ``attachment_ids_from_untrusted_context`` can attribute evidence (P4).
            source = f"attachment:{attachment_id}:{self.filename}"
            blocks.append(
                AttachmentContextBlock(
                    attachment_id=attachment_id,
                    filename=self.filename,
                    source=source,
                    fenced_text=wrap_untrusted_tool_output(self.contract_text, source=source),
                    action="allow",
                    page_count=1,
                    mime_type=self.mime_type,
                    text_state="extracted",
                    contains_pii=False,
                )
            )
        return AttachmentTurnContext(blocks=tuple(blocks))


__all__ = ["DEFAULT_DOCX_FILENAME", "DOCX_MIME", "AgentNStubAttachmentService"]
