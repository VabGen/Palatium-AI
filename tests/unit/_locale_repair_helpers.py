# tests/unit/_locale_repair_helpers.py

"""Builders shared by the two locale-repair suites (commit 2: F1/F2; anchor PR: A+C+form).

A private module rather than ``conftest.py``: the builders are part of commit 2 and must
travel with it, while each suite's import list stays explicit. The ``_`` prefix keeps
pytest from collecting this file as a test module.

Nothing here asserts: a shared assertion would make one suite's failure look like the
other's, and the anchor PR must be reviewable as "new tests only".
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from palatium_ai.application.agents.formatter import repair
from palatium_ai.application.agents.formatter.config import FORMATTER_CONFIG
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import ContentBlock, ContentDocument, DocumentMeta, ParagraphBlock
from palatium_ai.domain.content.citations.models import CitationRef
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.memory.tool_output import wrap_untrusted_tool_output

if TYPE_CHECKING:
    from pydantic import BaseModel

    from palatium_ai.domain.agents.agent_config import AgentConfig
    from palatium_ai.domain.llm.models import LLMResponseFormat

ATTACHMENT_REF = "dogovor.pdf"
QUOTE = "Договор заключён на одиннадцать месяцев."
CITATION = CitationRef(
    source_ref=ATTACHMENT_REF,
    source_id="11111111-1111-1111-1111-111111111111",
    quote=QUOTE,
    page=1,
    anchor="page_location",
)

#: Two declared sources so the fixtures' ``[1]`` / ``[2]`` are *resolvable* cites.
#: The final boundary strips markers that have no declared source (alive UX 2026-12-04),
#: so a repair fixture that cites ``[1]``/``[2]`` must declare them or the rewrite would
#: be compared with its markers already removed.
_LEFT_ID = "11111111-1111-1111-1111-111111111111"
_RIGHT_ID = "22222222-2222-2222-2222-222222222222"
CITATION_CONTEXT = (
    wrap_untrusted_tool_output("левый файл", source=f"attachment:{_LEFT_ID}:Договор.pdf")
    + "\n"
    + wrap_untrusted_tool_output("правый файл", source=f"attachment:{_RIGHT_ID}:Смета.xlsx")
)


class StubHarness:
    """Records every call; returns scripted completions (only ``call_llm`` is used)."""

    def __init__(self, responses: list[LLMCompletion]) -> None:
        self._responses = list(responses)
        self.calls: list[list[ChatMessage]] = []

    async def call_llm(
        self,
        config: AgentConfig,
        messages: list[ChatMessage],
        *,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        max_tokens: int | None = None,
        verbosity: object = None,
    ) -> LLMCompletion:
        _ = config, response_format, response_model, max_tokens, verbosity
        self.calls.append(list(messages))
        return self._responses.pop(0)


def task(*, requires_review: bool = False, provenance: str = "verified") -> FormatterInput:
    return FormatterInput(
        task_id="t-repair-guards",
        context_packet=ContextPacket(
            task_id="t-repair-guards",
            user_text="hi",
            task_kind="knowledge_request",
            route="researcher",
            route_plan="answer",
            requires_mcp=False,
            execution_plan=ToolExecutionPlan(
                strategy="reason_only",
                requires_tool_call=False,
                rationale="r",
            ),
            context_summary="s",
            untrusted_context=CITATION_CONTEXT,
        ),
        worker_summary="draft",
        response_locale="en-US",
        requires_review=requires_review,
        provenance=provenance,  # type: ignore[arg-type]
    )


def russian(*blocks: ContentBlock) -> ContentDocument:
    return ContentDocument(
        schema_version=1,
        locale="ru-RU",
        title=None,
        blocks=blocks,
        actions=(),
        meta=DocumentMeta(confidence=0.8),
    )


def two_claims() -> ContentDocument:
    """Two measured claims, each carrying its own anchor."""
    return russian(
        ParagraphBlock(text="Срок поставки — 10 дней [1]."),
        ParagraphBlock(text="Штраф — 0,1% за день просрочки [2]."),
    )


async def run_repair(document: ContentDocument, translated: str) -> ContentDocument:
    """One repair pass whose only scripted answer is ``translated``."""
    harness = StubHarness([LLMCompletion(content=translated, model="test")])
    return await repair.maybe_repair_locale(
        harness=harness,  # type: ignore[arg-type]
        config=FORMATTER_CONFIG,
        messages=[ChatMessage(role="user", content="format this")],
        document=document,
        task_input=task(),
        max_tokens=1_024,
    )
