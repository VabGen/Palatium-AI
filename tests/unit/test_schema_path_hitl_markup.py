# tests/unit/test_schema_path_hitl_markup.py

"""V1/V3: the *schema* document path must not print our protocol tags either.

The Formatter is schema-first (I9), so the primary contract is a JSON document whose
``actions[]`` is a separate field — the parser mints nothing from text. The markdown
parser still runs ``_extract_hitl`` over the raw answer, and S4/the deterministic path
(``test_source_path_hitl_markup``) strip the tag on their side. ``parse_formatter_document``
did not: a tag written into a paragraph reached ``plain_text()`` verbatim.

    parse_formatter_document('{"blocks":[{"type":"paragraph",
                                          "text":"Итог: <hitl-action …/>"}]}')
    → plain_text() == 'Итог: <hitl-action …/>'

A model that echoes the tag grammar (it is taught that grammar when the markdown contract
is in play, and format hints ask for cards) therefore leaks our notation into the answer
that is persisted, copied and exported — the same harm F18 removed from the 0-LLM paths,
one layer up the stack. The prompt forbids it; 055 says the guardrail belongs in code.

The rule is the one :func:`strip_hitl_markup` already owns, applied over a block payload:
every text field is scrubbed, ``code``/``formula`` bodies are exempt (they are data), and a
field that was *only* the tag is dropped rather than padded — an empty text field fails the
contract, and whitespace would fake content (050).

The streaming preview must agree (V1): ``block_delta`` frames carry the same typed blocks,
and a tag split across chunks must not paint its prefix (the scanner already holds an
incomplete internal marker for the same reason).
"""

from __future__ import annotations

import json

import pytest

from palatium_ai.application.agents.formatter.markdown_parser import markdown_to_content_document
from palatium_ai.application.agents.formatter.parsing import parse_formatter_document
from palatium_ai.application.agents.formatter.partial_document import (
    PartialDocumentScanner,
    PartialFrame,
)
from palatium_ai.domain.content import CodeBlock, ParagraphBlock

_TAG = '<hitl-action kind="confirm" label="Отправить" risk="low" />'
_TAG_MARKERS: tuple[str, ...] = ("<hitl", "hitl-", "/>")


def _document(*blocks: dict[str, object], title: str | None = None) -> str:
    return json.dumps(
        {
            "schema_version": 1,
            "locale": "ru-RU",
            "title": title,
            "blocks": list(blocks),
            "meta": {"confidence": 0.9, "requires_review": False, "source_refs": [], "interaction": "none"},
        },
        ensure_ascii=False,
    )


def _frames(raw: str, chunk_size: int) -> list[PartialFrame]:
    scanner = PartialDocumentScanner()
    frames: list[PartialFrame] = []
    for start in range(0, len(raw), chunk_size):
        frames.extend(scanner.feed(raw[start : start + chunk_size]))
    frames.extend(scanner.pending())
    return frames


def _render(frames: list[PartialFrame]) -> str:
    """What the append-only prose preview shows after all frames (client accumulator)."""
    out = ""
    for frame in frames:
        if not frame.text:
            continue
        if out and not frame.continues_prose:
            out += "\n\n"
        out += frame.text
    return out


def _typed(frames: list[PartialFrame]) -> list[object]:
    """Last typed block per index — the client upserts, so the last frame wins."""
    by_index: dict[int, object] = {}
    for frame in frames:
        if frame.block is not None and frame.index >= 0:
            by_index[frame.index] = frame.block
    return [by_index[index] for index in sorted(by_index)]


def _assert_no_tag_markup(painted: str) -> None:
    for marker in _TAG_MARKERS:
        assert marker not in painted, f"protocol markup {marker!r} painted: {painted!r}"


# --- the document boundary -------------------------------------------------------


def test_a_tag_in_a_paragraph_never_reaches_the_document() -> None:
    raw = _document({"type": "paragraph", "text": f"Итог: {_TAG} дальше"})

    plain = parse_formatter_document(raw).plain_text()

    _assert_no_tag_markup(plain)
    assert "Итог:" in plain
    assert "дальше" in plain


@pytest.mark.parametrize(
    "block, expected",
    (
        ({"type": "heading", "level": 2, "text": f"Раздел {_TAG}"}, "Раздел"),
        (
            {"type": "callout", "tone": "warning", "title": f"Внимание {_TAG}", "body": f"Тело {_TAG}"},
            "Тело",
        ),
        (
            {"type": "table", "columns": ["Поле", "Значение"], "rows": [[f"Статус {_TAG}", "Готово"]]},
            "Готово",
        ),
        (
            {"type": "steps", "items": [{"title": f"Шаг {_TAG}", "body": f"Описание {_TAG}"}]},
            "Описание",
        ),
        (
            {"type": "kv", "items": [{"label": f"Автор {_TAG}", "value": f"Иванов {_TAG}"}]},
            "Иванов",
        ),
        (
            {"type": "list", "style": "unordered", "items": [{"text": f"Пункт {_TAG}"}]},
            "Пункт",
        ),
    ),
)
def test_every_text_field_is_scrubbed_not_just_paragraphs(block: dict[str, object], expected: str) -> None:
    plain = parse_formatter_document(_document(block)).plain_text()

    _assert_no_tag_markup(plain)
    assert expected in plain


def test_a_verbatim_code_block_keeps_the_literal_tag() -> None:
    """A code sample showing the markup is data: the bytes are the point (I11)."""
    body = '<hitl-action kind="confirm" label="Отправить" />'
    document = parse_formatter_document(_document({"type": "code", "language": "html", "content": body}))

    code = document.blocks[0]
    assert isinstance(code, CodeBlock)
    assert code.content == body


def test_the_document_title_and_action_label_are_scrubbed_too() -> None:
    """Both are user-visible prose: the title above the answer, the button caption."""
    payload = json.dumps(
        {
            "schema_version": 1,
            "locale": "ru-RU",
            "title": f"Итог {_TAG}",
            "blocks": [{"type": "paragraph", "text": "Тело ответа."}],
            "actions": [{"kind": "confirm", "label": f"Отправить {_TAG}", "action_id": "a1"}],
            "meta": {"confidence": 0.9, "requires_review": False, "source_refs": [], "interaction": "confirm"},
        },
        ensure_ascii=False,
    )

    document = parse_formatter_document(payload)

    assert document.title is not None
    _assert_no_tag_markup(document.title)
    assert "Итог" in document.title
    # The rule removes notation, not layout: the space the tag left behind is trimmed
    # by the field's own owner (labels are captions), not by the strip.
    assert [action.label.strip() for action in document.actions] == ["Отправить"]


def test_a_block_that_was_only_the_tag_is_dropped_not_padded() -> None:
    """Nothing to show → the block goes; whitespace would fake content (050)."""
    raw = _document(
        {"type": "paragraph", "text": _TAG},
        {"type": "paragraph", "text": "Настоящий ответ."},
    )

    document = parse_formatter_document(raw)

    assert [block.type for block in document.blocks] == ["paragraph"]
    _assert_no_tag_markup(document.plain_text())
    assert "Настоящий ответ." in document.plain_text()


def test_the_schema_path_and_the_markdown_path_agree() -> None:
    """One rule, both parsers: the notation is not answer text anywhere."""
    payload = _document({"type": "paragraph", "text": f"Итог: {_TAG} дальше"})

    schema_plain = parse_formatter_document(payload).plain_text()
    markdown_plain = markdown_to_content_document(f"Итог: {_TAG} дальше", _task()).plain_text()

    assert schema_plain == markdown_plain


def _task() -> object:
    from palatium_ai.domain.agents.context_packet import ContextPacket
    from palatium_ai.domain.agents.formatter import FormatterInput
    from palatium_ai.domain.mcp.models import ToolExecutionPlan

    packet = ContextPacket(
        task_id="t-schema-hitl",
        user_text="подготовь ответ",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="answer",
        requires_mcp=False,
        execution_plan=ToolExecutionPlan(strategy="reason_only", requires_tool_call=False, rationale="r"),
        context_summary="s",
    )
    return FormatterInput(
        task_id="t-schema-hitl",
        context_packet=packet,
        worker_summary="",
        response_locale="ru-RU",
    )


# --- the streaming preview -------------------------------------------------------


@pytest.mark.parametrize("chunk_size", (1, 3, 7, 40))
def test_the_preview_never_paints_a_tag_the_document_drops(chunk_size: int) -> None:
    raw = _document(
        {"type": "paragraph", "text": f"Итог: {_TAG} дальше"},
        {"type": "paragraph", "text": "Настоящий ответ."},
    )

    frames = _frames(raw, chunk_size)
    _assert_no_tag_markup(_render(frames))
    for block in _typed(frames):
        _assert_no_tag_markup(json.dumps(block.model_dump(mode="json"), ensure_ascii=False))
    assert "Настоящий ответ." in _render(frames)


def test_a_tag_split_across_chunks_never_paints_its_prefix() -> None:
    """The scanner holds an unfinished tag instead of painting ``<hitl-a``."""
    raw = _document({"type": "paragraph", "text": f"Готово. {_TAG} конец."})
    split_at = raw.index("hitl-act") + len("hitl-act")

    scanner = PartialDocumentScanner()
    first = scanner.feed(raw[:split_at])
    for frame in first:
        _assert_no_tag_markup(frame.text)
    rest = scanner.feed(raw[split_at:])
    for frame in first + rest:
        _assert_no_tag_markup(frame.text)
        if isinstance(frame.block, ParagraphBlock):
            _assert_no_tag_markup(frame.block.text)
    assert "Готово." in _render(first + rest)
    assert "конец." in _render(first + rest)


def test_preview_blocks_match_the_final_document_for_a_tag_bearing_answer() -> None:
    """The existing parity gate, kept green with a tag in the payload."""
    raw = _document(
        {"type": "heading", "level": 2, "text": f"Раздел {_TAG}"},
        {"type": "paragraph", "text": f"Тело {_TAG}"},
        {"type": "code", "language": "html", "content": _TAG},
    )

    frames = _frames(raw, 5)

    assert _typed(frames) == list(parse_formatter_document(raw).blocks)
