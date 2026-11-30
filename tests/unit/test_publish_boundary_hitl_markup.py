"""Contract: protocol markup never survives publication (V1/S4, 050, 055).

``align_formatter_meta`` cleans every Formatter path, but a 0-LLM document can skip that
funnel entirely: a clarify turn asks the worker's own ``output.summary`` (S1), a memory
mutation paints a card label, a budget turn paints catalog copy. Those documents reach the
user through three carriers — the typed/flat preview (``emit_content_document``), the
``result`` SSE frame (``stream_result_frame``) and the persisted turn
(``assistant_turn_payload``) — and all three must agree about the grammar.

The failure this pins: the preview painted the tag while ``result`` dropped it (or the
reverse), so the user read our notation and then watched the answer repaint. One rule
(``domain.policies.hitl_markup``), one walk, three callers.
"""

from __future__ import annotations

from unittest.mock import patch

from palatium_ai.application.agents.formatter.answer_delta import emit_content_document
from palatium_ai.application.services.intent_turn_helpers import (
    assistant_turn_content,
    assistant_turn_payload,
    stream_result_frame,
)
from palatium_ai.application.services.turn_sse_bridge import TurnSseBridge, turn_sse_bridge
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.content import (
    CodeBlock,
    ContentDocument,
    DocumentMeta,
    ParagraphBlock,
)
from palatium_ai.domain.content.citations.models import CitationRef
from palatium_ai.domain.policies.hitl_markup import clean_document, contains_hitl_markup

ACTION_TAG = '<hitl-action kind="confirm" label="Отправить"/>'
CHOICE_TAG = '<hitl-choice options=\'["Да","Нет"]\'/>'


def _document(*blocks: object, title: str | None = None, citations: tuple[CitationRef, ...] = ()) -> ContentDocument:
    return ContentDocument(
        locale="ru-RU",
        title=title,
        blocks=blocks,  # type: ignore[arg-type]
        meta=DocumentMeta(confidence=0.9, citations=citations),
    )


def _result(document: ContentDocument) -> FormatterTaskResult:
    return FormatterTaskResult(
        task_id="t-1",
        agent_role="formatter",
        status="success",
        confidence=0.9,
        requires_review=False,
        output=document,
    )


def _drain(bridge: TurnSseBridge) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []
    while not bridge.queue.empty():
        events.append(bridge.queue.get_nowait())
    return events


def _preview(document: ContentDocument) -> list[dict[str, object]]:
    bridge = TurnSseBridge(stream_contract="structured_incremental")
    with turn_sse_bridge(bridge):
        emit_content_document(document)
    return _drain(bridge)


def _persisted_document(result: FormatterTaskResult) -> dict[str, object]:
    payload = assistant_turn_payload(result)
    assert payload is not None
    document = payload["document"]
    assert isinstance(document, dict)
    return document


def _result_document(result: FormatterTaskResult) -> dict[str, object]:
    frame = stream_result_frame(result, task_id="t-1", thread_id="th-1")
    framed = frame["result"]
    assert isinstance(framed, dict)
    document = framed["output"]
    assert isinstance(document, dict)
    return document


# ---- the three carriers agree ---------------------------------------------


def test_result_frame_never_carries_the_grammar() -> None:
    result = _result(_document(ParagraphBlock(text=f"{ACTION_TAG}Какой пункт уточнить?")))

    text = _result_document(result)["blocks"][0]["text"]  # type: ignore[index]

    assert text == "Какой пункт уточнить?"
    assert not contains_hitl_markup(str(text))


def test_persisted_turn_never_carries_the_grammar() -> None:
    result = _result(_document(ParagraphBlock(text=f"{CHOICE_TAG}Выберите вариант")))

    document = _persisted_document(result)

    assert document["blocks"][0]["text"] == "Выберите вариант"  # type: ignore[index]


def test_preview_paints_the_same_text_the_result_carries() -> None:
    """Preview == result is the whole point: a mismatch repaints the answer (040)."""
    result = _result(_document(ParagraphBlock(text=f"{ACTION_TAG}Подтвердить?"), title=f"{ACTION_TAG}Вопрос"))

    frames = _preview(result.output)  # type: ignore[arg-type]
    result_document = _result_document(result)

    painted = [str(frame["block"]["text"]) for frame in frames if frame["event"] == "block_delta"]  # type: ignore[index]
    carried = [str(block["text"]) for block in result_document["blocks"]]  # type: ignore[union-attr,index]
    assert painted == carried == ["Подтвердить?"]
    titles = [frame["title"] for frame in frames if frame["event"] == "document_title"]
    assert titles == ["Вопрос"] == [result_document["title"]]


def test_persisted_and_result_documents_are_the_same_document() -> None:
    result = _result(_document(ParagraphBlock(text=f"{ACTION_TAG}Один вопрос")))

    assert _persisted_document(result) == _result_document(result)


def test_legacy_preview_paints_the_clean_text() -> None:
    bridge = TurnSseBridge(stream_contract="legacy_markdown")
    with turn_sse_bridge(bridge):
        emit_content_document(_document(ParagraphBlock(text=f"{ACTION_TAG}Старый контракт")))
        frames = _drain(bridge)

    painted = "".join(str(frame["delta"]) for frame in frames)
    assert painted.strip() == "Старый контракт"
    assert not contains_hitl_markup(painted)


# ---- one walk, no rebuild when clean ---------------------------------------


def test_clean_document_keeps_identity() -> None:
    document = _document(ParagraphBlock(text="Обычный ответ"))

    cleaned, stripped = clean_document(document)

    assert cleaned is document
    assert stripped == 0


def test_dirty_document_is_rebuilt_as_the_same_type() -> None:
    document = _document(ParagraphBlock(text=f"{ACTION_TAG}Текст"))

    cleaned, stripped = clean_document(document)

    assert stripped == 1
    assert cleaned is not document
    assert type(cleaned) is type(document)
    assert cleaned.blocks[0].text == "Текст"  # type: ignore[union-attr]


def test_clean_result_frame_keeps_the_original_result_object() -> None:
    result = _result(_document(ParagraphBlock(text="Чистый ответ")))

    frame = stream_result_frame(result, task_id="t-1", thread_id="th-1")

    assert frame["result"] == result.model_dump(mode="json")


# ---- what must NOT be rewritten -------------------------------------------


def test_citation_quote_is_measured_text_and_stays_verbatim() -> None:
    """I3: ``meta.citations[].quote`` is evidence, not prose — it keeps the bytes."""
    quote = f"п. 4.2 {ACTION_TAG} оплата в течение 5 дней"
    document = _document(
        ParagraphBlock(text=f"{ACTION_TAG}Срок оплаты — 5 дней."),
        citations=(CitationRef(source_ref="s-1", quote=quote, anchor="char_location"),),
    )

    result = _result(document)
    for published in (_persisted_document(result), _result_document(result)):
        citations = published["meta"]["citations"]  # type: ignore[index]
        assert citations[0]["quote"] == quote


def test_code_and_formula_bodies_are_data_not_prose() -> None:
    """I11: verbatim blocks keep their bytes, the same exemption the parsers use."""
    code = f"payload = '{ACTION_TAG}'"
    document = _document(CodeBlock(language="python", content=code))

    result = _result(document)

    assert _result_document(result)["blocks"][0]["content"] == code  # type: ignore[index]


def test_tag_only_block_is_dropped_by_every_carrier() -> None:
    document = _document(ParagraphBlock(text=ACTION_TAG), ParagraphBlock(text="Настоящий ответ"))
    result = _result(document)

    frames = _preview(document)
    result_blocks = _result_document(result)["blocks"]  # type: ignore[index]
    persisted_blocks = _persisted_document(result)["blocks"]  # type: ignore[index]

    painted = [str(frame["block"]["text"]) for frame in frames if frame["event"] == "block_delta"]  # type: ignore[index]
    assert painted == ["Настоящий ответ"]
    assert [block["text"] for block in result_blocks] == ["Настоящий ответ"]
    assert [block["text"] for block in persisted_blocks] == ["Настоящий ответ"]


def test_truncated_tag_is_not_published_either() -> None:
    """A tag the model cut mid-attribute can never become an action: it is notation."""
    document = _document(ParagraphBlock(text='Проверьте\n<hitl-action kind="confirm" label="Отпр'))

    result = _result(document)

    text = _result_document(result)["blocks"][0]["text"]  # type: ignore[index]
    assert str(text).strip() == "Проверьте"
    assert not contains_hitl_markup(str(text))


def test_ordinary_angle_bracket_prose_is_untouched() -> None:
    document = _document(ParagraphBlock(text="Если a < b, то b > a."))
    result = _result(document)

    assert _result_document(result)["blocks"][0]["text"] == "Если a < b, то b > a."  # type: ignore[index]


# ---- the clarify path that motivated the boundary --------------------------


def test_clarify_document_from_worker_summary_is_published_clean() -> None:
    """S1: the clarify turn asks the worker's own sentence — model text, no align pass."""
    from palatium_ai.application.orchestration import nodes

    state = {
        "task_id": "t-1",
        "thread_id": "th-1",
        "user_text": "проверь договор",
        "response_locale": "ru-RU",
        "clarification_question": f"{ACTION_TAG}Уточните, пожалуйста, какой пункт?",
    }
    out = nodes._formatter_clarification_result(state)
    assert out is not None
    _, result = out

    assert result.output is not None
    previewed = _preview(result.output)
    painted = [str(frame["block"]["text"]) for frame in previewed if frame["event"] == "block_delta"]
    carried = [block["text"] for block in _result_document(result)["blocks"]]  # type: ignore[index,union-attr]

    assert painted == carried == ["Уточните, пожалуйста, какой пункт?"]


def test_assistant_turn_content_is_the_next_turns_message_and_is_clean() -> None:
    """A tag the model reads back from history is a tag it mirrors into the next answer."""
    result = _result(_document(ParagraphBlock(text=f"{ACTION_TAG}Задайте вопрос про пункт")))

    content = assistant_turn_content(result)

    assert content == "Задайте вопрос про пункт"
    assert not contains_hitl_markup(content)


def test_publish_boundary_logs_once_per_dirty_surface() -> None:
    result = _result(_document(ParagraphBlock(text=f"{ACTION_TAG}Вопрос")))

    with patch("palatium_ai.application.services.intent_turn_helpers.logger") as logger:
        assistant_turn_payload(result)
        logger.warning.assert_called_once()
        assert logger.warning.call_args.kwargs["surface"] == "persisted_turn"

    with patch("palatium_ai.application.services.intent_turn_helpers.logger") as logger:
        stream_result_frame(result, task_id="t-1", thread_id="th-1")
        logger.warning.assert_called_once()
        assert logger.warning.call_args.kwargs["surface"] == "result_frame"
