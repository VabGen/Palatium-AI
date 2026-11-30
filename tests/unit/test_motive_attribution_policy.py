"""C6: a fabricated self-attributed motive never reaches the user (deterministic gate).

The audit found neither the prompts nor any output guard stopped the writer from
explaining its behaviour with a feeling it does not have:

    «Я просто не хочу быть навязчивым, поэтому коротко.»

The fix is not a prompt request (020): ``MotiveAttributionPolicy`` removes that
sentence at the last user-facing boundary, ``align_formatter_meta``, and the answer
keeps every factual claim next to it. The tests below pin the borders that matter:
user quotes are untouched, an outcome preference is not a motive, and the metric
counts what the edit did.
"""

from __future__ import annotations

from typing import Any

import pytest

from palatium_ai.application.agents.formatter.parsing import align_formatter_meta
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import (
    CalloutBlock,
    ContentDocument,
    DocumentMeta,
    ListBlock,
    ListItem,
    ParagraphBlock,
)
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.motive_attribution import MotiveAttributionPolicy


def _document(*blocks: object) -> ContentDocument:
    return ContentDocument(
        locale="ru",
        title="Разбор файла",
        blocks=blocks,  # type: ignore[arg-type]
        meta=DocumentMeta(confidence=0.7),
    )


def _formatter_input(**overrides: object) -> FormatterInput:
    packet = ContextPacket(
        task_id="t1",
        user_text="что в файле?",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="research then format",
        requires_mcp=False,
        candidate_capabilities=(),
        execution_plan=ToolExecutionPlan(strategy="reason_only", requires_tool_call=False, rationale="r"),
        context_summary="A" * 200,
    )
    return FormatterInput(task_id="t1", context_packet=packet, **overrides)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "text",
    (
        "Я просто не хочу быть навязчивым.",
        "Я решил не уточнять, потому что это замедлит ответ.",
        "Мне показалось, что вопрос уже закрыт.",
        "Я намеренно не стал перечислять все строки.",
        "I just did not want to be intrusive.",
        "It seemed to me that the ask was already answered.",
    ),
)
def test_a_self_attributed_motive_is_detected(text: str) -> None:
    assert MotiveAttributionPolicy.has_motive(text)


@pytest.mark.parametrize(
    "text",
    (
        "Я не хочу, чтобы данные попали в другой тред.",
        "Файл не приложен к диалогу.",
    ),
)
def test_an_outcome_preference_is_not_a_motive(text: str) -> None:
    assert not MotiveAttributionPolicy.has_motive(text)


def test_quoted_speech_is_never_rewritten() -> None:
    text = "Пользователь написал: «Я не хотел вас перебивать». Это важно для тона."

    assert not MotiveAttributionPolicy.has_motive(text)
    assert MotiveAttributionPolicy.strip_text(text) == (text, 0)


def test_a_clean_text_is_returned_byte_for_byte() -> None:
    """No motive means no edit at all: whitespace and line breaks are not ours to normalise."""
    text = "Первая строка.\n\n  Вторая строка.  "

    assert MotiveAttributionPolicy.strip_text(text) == (text, 0)


def test_only_the_motive_sentence_is_removed_and_the_fact_stays() -> None:
    text = "Я просто не хочу быть навязчивым. Файл не найден в трёх источниках."

    remainder, removed = MotiveAttributionPolicy.strip_text(text)

    assert removed == 1
    assert remainder == "Файл не найден в трёх источниках."


def test_a_paragraph_that_was_only_a_motive_is_dropped() -> None:
    document = _document(
        ParagraphBlock(text="Я не хотел быть навязчивым."),
        ParagraphBlock(text="Найдено 4 совпадения."),
    )

    edit = MotiveAttributionPolicy.strip(document)

    assert edit.changed
    assert edit.stripped_sentences == 1
    assert edit.emptied_blocks == 1
    assert [block.text for block in edit.document.blocks if isinstance(block, ParagraphBlock)] == ["Найдено 4 совпадения."]


def test_a_list_item_with_a_motive_is_removed_but_the_list_survives() -> None:
    document = _document(
        ListBlock(
            items=(
                ListItem(text="Я просто не хотел быть навязчивым."),
                ListItem(text="Срок — 12.03.2026."),
            )
        )
    )

    edit = MotiveAttributionPolicy.strip(document)

    block = edit.document.blocks[0]
    assert isinstance(block, ListBlock)
    assert [item.text for item in block.items] == ["Срок — 12.03.2026."]


def test_a_list_of_only_motives_is_dropped_whole() -> None:
    document = _document(ListBlock(items=(ListItem(text="Мне показалось, что этого достаточно."),)))

    edit = MotiveAttributionPolicy.strip(document)

    assert edit.emptied_blocks == 1
    assert edit.document.blocks == ()


def test_a_callout_whose_body_was_a_motive_is_dropped() -> None:
    document = _document(
        CalloutBlock(title="Ограничение", body="Я намеренно не стал перечислять всё."),
    )

    edit = MotiveAttributionPolicy.strip(document)

    assert edit.emptied_blocks == 1
    assert edit.document.blocks == ()


def test_an_unrelated_answer_is_returned_unchanged() -> None:
    document = _document(ParagraphBlock(text="Файл прочитан полностью."))

    edit = MotiveAttributionPolicy.strip(document)

    assert not edit.changed
    assert edit.document is document


def test_the_edit_is_idempotent() -> None:
    document = _document(ParagraphBlock(text="Я просто не хотел быть навязчивым. Итог: 2 файла."))

    once = MotiveAttributionPolicy.strip(document)
    twice = MotiveAttributionPolicy.strip(once.document)

    assert once.changed
    assert not twice.changed


def test_align_formatter_meta_strips_the_motive_and_counts_the_outcome(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcomes: list[str] = []
    monkeypatch.setattr(agent_metrics, "record_motive_attribution", lambda *, outcome: outcomes.append(outcome))
    document = _document(ParagraphBlock(text="Я просто не хотел быть навязчивым. Ответ короткий."))

    aligned = align_formatter_meta(document, _formatter_input())

    assert "навязчив" not in aligned.plain_text()
    assert "Ответ короткий." in aligned.plain_text()
    assert outcomes == ["stripped"]


def test_align_formatter_meta_reports_an_emptied_answer_as_such(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcomes: list[str] = []
    monkeypatch.setattr(agent_metrics, "record_motive_attribution", lambda *, outcome: outcomes.append(outcome))
    document = _document(ParagraphBlock(text="Я просто не хотел быть навязчивым."))

    aligned = align_formatter_meta(document, _formatter_input())

    assert aligned.blocks == ()
    assert outcomes == ["emptied"]


def test_no_metric_series_is_created_for_a_clean_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Any] = []
    monkeypatch.setattr(agent_metrics, "record_motive_attribution", lambda *, outcome: calls.append(outcome))

    align_formatter_meta(_document(ParagraphBlock(text="Файл прочитан.")), _formatter_input())

    assert calls == []
