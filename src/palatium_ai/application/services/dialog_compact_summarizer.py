# src/palatium_ai/application/services/dialog_compact_summarizer.py

"""LLM dialog summarizer for ContextBuilder.compact (065) — map-reduce по целым репликам.

Прежняя версия отправляла ``dialog[:120_000]``: длинный диалог молча терял хвост, а
обрезанная реплика читалась моделью как утверждение (I5). Теперь текст делится на целые
реплики (``chunk_dialog_messages``), каждая порция суммируется отдельным вызовом, а
промежуточные сводки сводятся вместе, пока не останется одна. Ничего не отбрасывается и
не режется: цена — несколько вызовов вместо одного, что честно видно в бюджете хода.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from palatium_ai.domain.llm.models import ChatMessage
from palatium_ai.domain.policies.compact import chunk_dialog_messages, pack_items

if TYPE_CHECKING:
    from palatium_ai.domain.ports.llm import LLMPort

_SYSTEM = """You compress a chat transcript for agent context.
Keep goals, decisions, open questions, and durable user facts.
Drop chit-chat and repeated formatting noise. Do not invent facts.
Return plain text summary only (no JSON)."""

#: Размер одной порции запроса. Это ограничение размера запроса, а не бюджет контекста:
#: превышение возможно только на одну целую реплику (см. ``chunk_dialog_messages``).
DEFAULT_CHUNK_CHARS = 120_000

#: Сколько уровней сведения допускается. Сводки короткие, поэтому на практике хватает
#: одного уровня; предел нужен, чтобы цикл не мог стать бесконечным на патологической сводке,
#: которая сама больше лимита. При исчерпании тексты склеиваются (ничего не теряется).
MAX_MERGE_LEVELS = 4


class LlmDialogSummarizer:
    """Map-reduce summarizer implementing DialogSummarizerPort (no truncation)."""

    def __init__(
        self,
        llm: LLMPort,
        *,
        model: str | None = None,
        temperature: float = 0.0,
        chunk_chars: int = DEFAULT_CHUNK_CHARS,
        max_merge_levels: int = MAX_MERGE_LEVELS,
    ) -> None:
        if chunk_chars <= 0:
            msg = "chunk_chars must be positive"
            raise ValueError(msg)
        self._llm = llm
        self._model = model
        self._temperature = temperature
        self._chunk_chars = chunk_chars
        self._max_merge_levels = max(0, max_merge_levels)

    async def summarize_dialog(self, dialog: str) -> str:
        chunks = chunk_dialog_messages(dialog, max_chars=self._chunk_chars)
        if not chunks:
            return ""
        if len(chunks) == 1:
            return await self._summarize_once(chunks[0])

        summaries = [await self._summarize_once(chunk) for chunk in chunks]
        summaries = [summary for summary in summaries if summary]
        if not summaries:
            return ""

        for _ in range(self._max_merge_levels):
            groups = pack_items(summaries, max_chars=self._chunk_chars)
            if len(groups) >= len(summaries):
                # Свести больше нечем: каждая сводка уже сама по себе порция. Склеиваем —
                # потерять часть сводки хуже, чем отдать чуть более длинный текст.
                break
            summaries = [await self._summarize_once("\n\n".join(group)) for group in groups]
            summaries = [summary for summary in summaries if summary]
            if len(summaries) <= 1:
                break
        return "\n\n".join(summaries).strip()

    async def _summarize_once(self, text: str) -> str:
        completion = await self._llm.generate(
            [
                ChatMessage(role="system", content=_SYSTEM),
                ChatMessage(role="user", content=text),
            ],
            model=self._model,
            temperature=self._temperature,
        )
        return completion.content.strip()


__all__ = ("DEFAULT_CHUNK_CHARS", "MAX_MERGE_LEVELS", "LlmDialogSummarizer")
