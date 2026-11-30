"""A phatic answer is an utterance — document chrome on it is a report (I20).

The screenshot that motivated the guard (2026-11-20): the user typed «привет» and got
«Ситуация / РЕКОМЕНДАЦИИ» — a headed report with a callout explaining that the name was
in ``user_facts`` but absent from ``<formatter_input>``. The model answered about the
payload, not the user. These tests pin the structural check, not any phrase.
"""

from __future__ import annotations

from palatium_ai.domain.content import (
    CalloutBlock,
    ContentDocument,
    DocumentMeta,
    HeadingBlock,
    ListBlock,
    ListItem,
    ParagraphBlock,
)
from palatium_ai.domain.policies.meta_answer import MetaAnswerPolicy


def _document(*blocks: object, title: str | None = None) -> ContentDocument:
    return ContentDocument(
        locale="ru",
        title=title,
        blocks=blocks,  # type: ignore[arg-type]
        meta=DocumentMeta(confidence=0.5),
    )


def test_a_greeting_is_an_utterance() -> None:
    verdict = MetaAnswerPolicy.evaluate(
        task_kind="social_conversation",
        document=_document(ParagraphBlock(text="Здравствуйте, Анна! Чем помочь?")),
    )

    assert verdict.leaked is False
    assert verdict.reason == "utterance"


def test_two_short_paragraphs_are_still_a_greeting() -> None:
    """«Здравствуйте!» + «Чем помочь?» is two paragraphs and still one spoken line."""
    verdict = MetaAnswerPolicy.evaluate(
        task_kind="social_conversation",
        document=_document(
            ParagraphBlock(text="Здравствуйте!"),
            ParagraphBlock(text="Чем помочь?"),
        ),
    )

    assert verdict.leaked is False


def test_the_reported_report_on_a_greeting_is_refused() -> None:
    """Exact shape of the live leak: heading + callout + list on a phatic turn."""
    reported = _document(
        HeadingBlock(level=2, text="Ситуация"),
        ParagraphBlock(
            text=(
                "Пользователь ожидает, что вы запомнили его имя из предыдущих сообщений. "
                "Однако в текущем контексте диалога информация о его имени отсутствует."
            )
        ),
        CalloutBlock(tone="warning", body="Техническое решение: используйте внешнюю память."),
        ListBlock(
            style="unordered",
            items=(ListItem(text="Передайте имя пользователя в поле памяти"),),
        ),
    )

    verdict = MetaAnswerPolicy.evaluate(task_kind="social_conversation", document=reported)

    assert verdict.leaked is True
    assert verdict.reason == "structure_on_utterance:heading"


def test_a_title_on_a_greeting_is_structure() -> None:
    verdict = MetaAnswerPolicy.evaluate(
        task_kind="social_conversation",
        document=_document(ParagraphBlock(text="Здравствуйте!"), title="Ситуация"),
    )

    assert verdict.leaked is True
    assert verdict.reason == "title_on_utterance"


def test_long_prose_is_refused_even_without_chrome() -> None:
    """A greeting has no third paragraph and no 320-character essay."""
    verdict = MetaAnswerPolicy.evaluate(
        task_kind="social_conversation",
        document=_document(
            ParagraphBlock(text="Первое."),
            ParagraphBlock(text="Второе."),
            ParagraphBlock(text="Третье."),
        ),
    )

    assert verdict.leaked is True
    assert verdict.reason == "too_many_paragraphs"


def test_a_non_phatic_turn_keeps_its_structure() -> None:
    """The guard is scoped to the one kind a model composes; an analysis is not a leak."""
    analysis = _document(
        HeadingBlock(level=2, text="Риски"),
        ParagraphBlock(text="Срок сжатый."),
        CalloutBlock(tone="warning", body="Срок сжатый относительно объёма."),
    )

    verdict = MetaAnswerPolicy.evaluate(task_kind="knowledge_request", document=analysis)

    assert verdict.leaked is False
    assert verdict.reason == "not_utterance_kind"
