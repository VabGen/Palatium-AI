# src/palatium_ai/domain/ports/context_compact.py

"""Port for dialog summarization during ContextBuilder.compact (065)."""

from __future__ import annotations

from typing import Protocol


class DialogSummarizerPort(Protocol):
    """Сводка диалога для компакции: короче — да, потерять реплику — нет.

    Реализация обязана работать с длинным входом через map-reduce по **целым** репликам
    (``domain.policies.compact.chunk_dialog_messages``), а не обрезкой строки по символам:
    половина реплики читается моделью как утверждение пользователя (I5). Ни одна реплика
    не должна исчезнуть из сводки молча — только через явную пометку в тексте.
    """

    async def summarize_dialog(self, dialog: str) -> str:
        """Return a shorter dialog summary; must not invent facts and must not truncate."""
        ...
