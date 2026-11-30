"""V1: a raw ``<hitl-*>`` protocol tag never reaches a preview frame.

The Formatter model writes the control as XML inside its Markdown; the parser turns
it into ``actions[]`` and removes it from the text, so the finished document never
carries it. The SSE preview is built from the same buffer *before* the parse, and a
frame that painted the tag would show the user raw protocol syntax that disappears at
``result`` — a guaranteed visible swap (040), and our notation leaked as content (055).

The parser needs the tag, the preview must not have it: that asymmetry is the contract
pinned here, end to end (frames → parse buffer → document).
"""

from __future__ import annotations

from collections.abc import Iterable

from palatium_ai.application.agents.formatter.icon_sanitizer import strip_hitl_markup
from palatium_ai.application.agents.formatter.markdown_parser import (
    markdown_to_content_document,
)
from palatium_ai.application.agents.formatter.stream_delta import FormatterMarkdownEmitter
from palatium_ai.application.services.turn_sse_bridge import TurnSseBridge
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan

#: Any character sequence that only the tag grammar produces. A frame containing one
#: of these painted our notation — whole (``<hitl-action``), a prefix (``<hitl-a``) or
#: the attribute text a naive ``[^>]*`` cut leaves behind (``> b"/>``).
_TAG_MARKERS: tuple[str, ...] = ("<hitl", "hitl-", "hitl_")


def _task(*, review: bool = False, choice: bool = False) -> FormatterInput:
    return FormatterInput(
        task_id="t-hitl-stream",
        context_packet=ContextPacket(
            task_id="t-hitl-stream",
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
        ),
        worker_summary="x",
        requires_review=review,
        requires_user_choice=choice,
        response_locale="ru-RU",
    )


def _drain(bridge: TurnSseBridge) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []
    while not bridge.queue.empty():
        events.append(bridge.queue.get_nowait())
    return events


def _of_event(events: Iterable[dict[str, object]], event_name: str) -> str:
    """Concatenated payload of one frame kind.

    ``text_delta`` and ``answer_delta`` carry the same text (dual emit for the
    migration window), so they are asserted separately instead of summed.
    """
    key = "content" if event_name == "text_delta" else "delta"
    return "".join(str(event.get(key) or "") for event in events if event.get("event") == event_name)


def _assert_no_tag_markup(painted: str) -> None:
    for marker in _TAG_MARKERS:
        assert marker not in painted, f"protocol markup {marker!r} painted: {painted!r}"


def _assert_clean_frames(events: Iterable[dict[str, object]]) -> tuple[str, str]:
    """Both preview channels, asserted independently; returns ``(text, answer)``."""
    text = _of_event(events, "text_delta")
    answer = _of_event(events, "answer_delta")
    _assert_no_tag_markup(text)
    _assert_no_tag_markup(answer)
    return text, answer


def test_complete_hitl_action_tag_is_not_painted_but_is_parsed() -> None:
    """Preview without the tag, buffer with it, document with an action and clean text."""
    markdown = 'Готово к отправке.\n\n<hitl-action kind="confirm" label="Отправить" />\n'
    bridge = TurnSseBridge()
    emitter = FormatterMarkdownEmitter(bridge=bridge, replace_pending=False)

    emitter.on_delta(markdown)
    text, answer = _assert_clean_frames(_drain(bridge))
    assert "Готово к отправке." in text
    assert "Готово к отправке." in answer
    # The parse buffer keeps the tag: the action can only be minted from it.
    assert "<hitl-action" in emitter.buffer

    document = markdown_to_content_document(emitter.finish(), _task(review=True))
    assert [action.label for action in document.actions] == ["Отправить"]
    assert document.meta.interaction == "confirm"
    _assert_no_tag_markup(document.plain_text())


def test_tag_split_across_chunks_paints_no_prefix() -> None:
    """A chunk boundary inside the tag holds the whole fragment in the carry tail."""
    bridge = TurnSseBridge()
    emitter = FormatterMarkdownEmitter(bridge=bridge, replace_pending=False)

    for chunk in ("Смотрите: ", "<hitl-act", 'ion kind="confirm" ', 'label="Отправить" />', " Готово."):
        emitter.on_delta(chunk)

    text, _answer = _assert_clean_frames(_drain(bridge))
    assert "Смотрите:" in text
    assert "Готово." in text
    assert 'label="Отправить"' in emitter.buffer


def test_hitl_choice_with_options_split_across_chunks_paints_no_prefix() -> None:
    """``hitl-choice`` carries a JSON array; only its closing ``>`` ends the hold."""
    bridge = TurnSseBridge()
    emitter = FormatterMarkdownEmitter(bridge=bridge, replace_pending=False)

    markdown = 'Какой вариант? <hitl-choice options=\'["Первый","Второй"]\' /> Готово.'
    for index in range(0, len(markdown), 7):  # deliberately cuts inside tags and quotes
        emitter.on_delta(markdown[index : index + 7])

    _text, _answer = _assert_clean_frames(_drain(bridge))

    document = markdown_to_content_document(emitter.finish(), _task(choice=True))
    assert [action.label for action in document.actions] == ["Первый", "Второй"]
    assert document.meta.interaction == "choice"


def test_stream_ending_inside_tag_paints_nothing_of_it() -> None:
    """An unterminated tag at end of stream is flushed to the buffer, never painted."""
    bridge = TurnSseBridge()
    emitter = FormatterMarkdownEmitter(bridge=bridge, replace_pending=False)

    emitter.on_delta('Текст. <hitl-action kind="confirm" label="Отпр')
    text, _answer = _assert_clean_frames(_drain(bridge))
    assert "Текст." in text

    buffered = emitter.finish()
    _text, _answer = _assert_clean_frames(_drain(bridge))
    # The buffer still has the bytes; the document drops them with the same rule.
    assert "<hitl-action" in buffered
    document = markdown_to_content_document(buffered, _task(review=True))
    _assert_no_tag_markup(document.plain_text())
    assert document.actions == ()


def test_quoted_angle_bracket_does_not_end_the_tag_early() -> None:
    """C14: ``[^>]*`` would cut at the ``>`` inside a label and leak the remainder."""
    label = "Передать в СЭД > Отдел документооборота"
    markdown = f'Готово.\n\n<hitl-action kind="confirm" label="{label}" />\n'
    bridge = TurnSseBridge()
    emitter = FormatterMarkdownEmitter(bridge=bridge, replace_pending=False)

    emitter.on_delta(markdown)
    text, _answer = _assert_clean_frames(_drain(bridge))
    assert "Готово." in text
    assert "Отдел документооборота" not in text

    document = markdown_to_content_document(emitter.finish(), _task(review=True))
    assert [action.label for action in document.actions] == [label]


def test_fallback_draft_never_paints_a_hitl_tag() -> None:
    """The pre-token fallback paints the worker draft, which must not carry the tag."""
    bridge = TurnSseBridge()
    emitter = FormatterMarkdownEmitter(bridge=bridge, replace_pending=False)
    draft = 'Черновик ответа.\n\n<hitl-action kind="confirm" label="Отправить" />\n\nКонец.'

    emitter.emit_fallback_prose(draft)

    text, answer = _assert_clean_frames(_drain(bridge))
    assert "Черновик ответа." in text
    assert "Конец." in text
    assert "Черновик ответа." in answer


def test_preview_and_document_agree_on_the_final_text() -> None:
    """The swap V1 describes: every painted character survives into the document."""
    markdown = 'Итог: документ проверен.\n\n<hitl-choice options=\'["Отправить","Отменить"]\' />\n\nНужно ваше решение.'
    bridge = TurnSseBridge()
    emitter = FormatterMarkdownEmitter(bridge=bridge, replace_pending=False)
    for index in range(0, len(markdown), 11):
        emitter.on_delta(markdown[index : index + 11])

    text, _answer = _assert_clean_frames(_drain(bridge))
    document = markdown_to_content_document(emitter.finish(), _task(choice=True))
    plain = document.plain_text()

    for fragment in ("Итог: документ проверен.", "Нужно ваше решение."):
        assert fragment in text
        assert fragment in plain
    _assert_no_tag_markup(plain)
    assert [action.label for action in document.actions] == ["Отправить", "Отменить"]


def test_strip_hitl_markup_keeps_the_answer_around_stray_markup() -> None:
    """Unit contract of the strip: complete tags and a truncated tail go, prose stays."""
    assert strip_hitl_markup('Текст <hitl-action kind="confirm" label="Ok" /> дальше') == "Текст  дальше"
    assert strip_hitl_markup("Текст </hitl-action> дальше") == "Текст  дальше"
    # Truncated tag with prose on the next line: only the broken line goes.
    assert strip_hitl_markup('Вступление <hitl-action kind="confirm"\nВторой абзац.') == ("Вступление \nВторой абзац.")
    assert strip_hitl_markup("Без разметки.") == "Без разметки."
