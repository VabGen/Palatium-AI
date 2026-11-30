# tests/unit/test_compact_message_boundaries.py

"""Компакция режет по репликам, а не по символам (I5).

Шов из docs/slo.md: «компакция остаётся последним местом с посимвольной логикой в
рантайме». Здесь закрыты обе стороны:

* ``LlmDialogSummarizer`` больше не отправляет ``dialog[:120_000]``: длинный диалог идёт
  map-reduce по целым репликам, каждая реплика попадает в модель неповреждённой;
* ``CompactPolicy.extractive_summary`` набирает голову/хвост целыми репликами и сообщает
  измеренное число пропущенных реплик вместо обрезки посреди фразы.

Проверка «не повреждена» — подстрокой по каждому отправленному промпту и по результату:
обрезанная реплика перестаёт находиться целиком.
"""

from __future__ import annotations

from typing import Any

import pytest

from palatium_ai.application.services.dialog_compact_summarizer import LlmDialogSummarizer
from palatium_ai.domain.policies.compact import (
    CompactPolicy,
    chunk_dialog_messages,
    split_dialog_messages,
)
from tests.conftest import FakeLLMPort


class _RecordingLLM(FakeLLMPort):
    """LLMPort-двойник: запоминает промпты, отвечает нумерованной сводкой.

    Наследование (а не свой класс) держит контракт порта честным: если LLMPort расширится,
    тест перестанет собираться, а не будет тихо проверять вчерашний интерфейс.
    """

    def __init__(self, reply_len: int = 40) -> None:
        super().__init__(content="")
        self._reply_len = reply_len

    async def generate(self, *args: Any, **kwargs: Any) -> Any:
        self._content = f"summary-{len(self.calls) + 1}-" + ("s" * self._reply_len)
        return await super().generate(*args, **kwargs)

    @property
    def prompts(self) -> list[str]:
        return [call[-1].content for call in self.calls]


def _dialog(replies: int, *, chars: int = 400) -> tuple[str, ...]:
    """Диалог из ``replies`` реплик: у каждой уникальный маркер, чтобы искать её целиком."""
    segments: list[str] = []
    for index in range(replies):
        role = "user" if index % 2 == 0 else "assistant"
        filler = f"r{index:03d}" + ("x" * chars)
        segments.append(f"{role}: {filler}")
    return tuple(segments)


def test_split_keeps_multiline_reply_whole() -> None:
    dialog = "user: first line\nsecond line of the same reply\nassistant: answer\nline two"
    assert split_dialog_messages(dialog) == (
        "user: first line\nsecond line of the same reply",
        "assistant: answer\nline two",
    )


def test_chunk_dialog_never_breaks_a_reply() -> None:
    segments = _dialog(30)
    chunks = chunk_dialog_messages("\n".join(segments), max_chars=1_500)
    assert len(chunks) > 1, "тест должен заставить упаковщик резать"
    for chunk in chunks:
        for segment in split_dialog_messages(chunk):
            assert segment in segments, f"порция содержит обрезанную реплику: {segment[:60]!r}"


def test_oversized_single_reply_stays_whole() -> None:
    big = "user: " + ("z" * 5_000)
    chunks = chunk_dialog_messages(f"user: hi\n{big}\nassistant: ok", max_chars=1_000)
    assert big in chunks, "реплика больше лимита должна остаться целой отдельной порцией"


@pytest.mark.asyncio()
async def test_summarizer_never_truncates_long_dialog() -> None:
    """Было: ``dialog[:120_000]``. Стало: все реплики уходят в модель целиком."""
    segments = _dialog(400, chars=400)  # ~160k символов — больше прежнего среза
    dialog = "\n".join(segments)
    assert len(dialog) > 120_000, "нужен диалог длиннее старого среза"

    llm = _RecordingLLM()
    summarizer = LlmDialogSummarizer(llm, chunk_chars=20_000)
    summary = await summarizer.summarize_dialog(dialog)

    assert summary, "сводка не должна быть пустой"
    assert len(llm.prompts) > 1, "длинный диалог суммируется частями, а не одним срезом"
    sent = "\n".join(llm.prompts)
    for segment in segments:
        assert segment in sent, f"реплика не дошла до модели целиком: {segment[:40]!r}"


@pytest.mark.asyncio()
async def test_summarizer_reduces_to_single_summary() -> None:
    llm = _RecordingLLM(reply_len=20)
    summarizer = LlmDialogSummarizer(llm, chunk_chars=1_200)
    summary = await summarizer.summarize_dialog("\n".join(_dialog(40, chars=200)))

    # Последний вызов — сведение: его вход состоит из сводок, а не из реплик диалога.
    assert "summary-" in llm.prompts[-1]
    assert summary.startswith("summary-")


@pytest.mark.asyncio()
async def test_summarizer_empty_dialog_makes_no_calls() -> None:
    llm = _RecordingLLM()
    summarizer = LlmDialogSummarizer(llm, chunk_chars=1_000)
    assert await summarizer.summarize_dialog("   \n  ") == ""
    assert llm.prompts == []


def test_extractive_summary_keeps_replies_whole() -> None:
    segments = _dialog(20, chars=600)
    out = CompactPolicy.extractive_summary("\n".join(segments), tokens_before=9_000)

    assert "method=extractive" in out
    assert "middle omitted by compact" in out
    assert "omitted_messages=" in out
    for segment in segments:
        if segment in out:
            assert f"{segment}\n" in out or out.endswith(segment), "попавшая реплика должна быть целиком"


def test_extractive_summary_never_cuts_newest_reply() -> None:
    """Самая новая реплика больше бюджета хвоста: не режем её, а меряем (норма I5).

    Доменная норма та же, что у ``render_history_block``: половина фразы читается моделью
    как утверждение пользователя, поэтому вместо неё — пометка с точной длиной.
    """
    newest = "assistant: " + ("n" * 9_000)
    dialog = "\n".join((*_dialog(4, chars=800), newest))
    out = CompactPolicy.extractive_summary(dialog, tokens_before=12_000)

    assert newest not in out, "обрезанная реплика не должна попасть в контекст"
    assert "newest_oversized=true" in out
    assert f"[ход: {len(newest)} симв., не помещается в лимит целиком]" in out
    assert "omitted_messages=" in out


def test_extractive_summary_under_budget_is_marked_but_complete() -> None:
    segments = _dialog(2, chars=100)
    out = CompactPolicy.extractive_summary("\n".join(segments), tokens_before=10)
    assert "note=under_slice_budget" in out
    for segment in segments:
        assert segment in out
