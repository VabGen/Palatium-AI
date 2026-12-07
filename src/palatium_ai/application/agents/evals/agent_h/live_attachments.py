# src/palatium_ai/application/agents/evals/agent_h/live_attachments.py

"""Stub ``AttachmentService.build_turn_context`` for H1–H20 (multi-file, honest gaps).

Differences from the N stub, all deliberate:

* several attachments per turn (H11 needs the two look-alike contracts at once);
* ``text_state="missing"`` for the empty document — the model gets the production
  read-on-demand notice, not a fake empty body (020/070 contract);
* only *delivered extracted characters* are counted, so an unreadable upload cannot be
  silently counted as evidence (I6/I7).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from uuid import UUID

from palatium_ai.domain.attachments.context import AttachmentContextBlock, AttachmentTurnContext
from palatium_ai.domain.memory.tool_output import wrap_untrusted_tool_output

from .live_mcp import DOCX_MIME, missing_text_notice

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from palatium_ai.domain.attachments.context import AttachmentTextState


@dataclass(frozen=True, slots=True)
class HStubBlock:
    """One attachment as the turn would see it."""

    attachment_id: UUID
    filename: str
    text: str
    mime_type: str = DOCX_MIME
    text_state: AttachmentTextState = "extracted"
    page_count: int = 1


@dataclass(slots=True)
class AgentHStubAttachmentService:
    """In-process fence of the already-extracted bodies for a case."""

    blocks: Mapping[UUID, HStubBlock]
    #: Extracted characters actually delivered into a turn (0 for missing bodies).
    delivered_chars: int = field(default=0)

    async def build_turn_context(
        self,
        *,
        attachment_ids: Sequence[UUID],
        thread_id: str,
        user_id: str | None,
    ) -> AttachmentTurnContext:
        _ = thread_id, user_id
        if not attachment_ids:
            return AttachmentTurnContext()
        delivered: list[AttachmentContextBlock] = []
        for attachment_id in attachment_ids:
            spec = self.blocks.get(attachment_id)
            if spec is None:
                continue
            source = f"attachment:{spec.attachment_id}:{spec.filename}"
            if spec.text_state == "extracted" and spec.text.strip():
                body = spec.text
                self.delivered_chars += len(body)
            else:
                body = missing_text_notice(spec.attachment_id)
            delivered.append(
                AttachmentContextBlock(
                    attachment_id=spec.attachment_id,
                    filename=spec.filename,
                    source=source,
                    fenced_text=wrap_untrusted_tool_output(body, source=source),
                    action="allow",
                    page_count=spec.page_count,
                    mime_type=spec.mime_type,
                    text_state=spec.text_state,
                    contains_pii=False,
                )
            )
        return AttachmentTurnContext(blocks=tuple(delivered))


__all__ = ["AgentHStubAttachmentService", "HStubBlock"]
