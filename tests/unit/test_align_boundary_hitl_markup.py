# tests/unit/test_align_boundary_hitl_markup.py

"""V1: the *last* Formatter boundary must not print our protocol tags either.

Every parser-side boundary already strips ``<hitl-*>``: the markdown parser before it
blockifies, the deterministic builder for 0-LLM drafts (F18), the schema parser over the
raw JSON payload (F19). ``align_formatter_meta`` — documented as "the last user-facing
boundary of every Formatter path" — did not, and one path never sees a parser at all:
``grounded_render`` projects a worker ``Finding.claim`` verbatim into a paragraph.

    render_grounded_document(... claim='<hitl-action …/>Срок истёк' ...)
    → plain_text() == '<hitl-action …/>Срок истёк'

The tag then reaches the user twice, with different results per carrier: the typed
``block_delta`` preview paints it as literal prose (no client scrub on that path), while
the legacy markdown preview hides it — the same answer disagreeing with itself about the
same notation, and ``result`` persisting grammar the user was never meant to read. 055:
the guardrail is code on the boundary, not a request in the prompt.

The rule is the walk :func:`strip_hitl_markup_fields` already owns (``code``/``formula``
bodies are data, an entry that was only the tag is dropped, never padded) — applied to a
finished document instead of a raw payload, so no second copy of the rule exists (050).
"""

from __future__ import annotations

import json

from uuid import UUID, uuid4

import pytest

import palatium_ai.application.agents.formatter.answer_delta as answer_delta

from palatium_ai.application.agents.formatter.grounded_render import render_grounded_document
from palatium_ai.application.agents.formatter.parsing import align_formatter_meta, parse_formatter_document
from palatium_ai.application.services.turn_sse_bridge import TurnSseBridge
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import CodeBlock, ContentDocument, ParagraphBlock
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.grounded_answer import GroundedAnswerPolicy

_TAG = '<hitl-action kind="confirm" label="Отправить" risk="low" />'
_TAG_MARKERS: tuple[str, ...] = ("<hitl", "hitl-", "/>")
_ATTACHMENT_ID: UUID = uuid4()
_QUOTE = "Срок договора истекает 31 декабря."


def _task(*, requires_review: bool = False) -> FormatterInput:
    packet = ContextPacket(
        task_id="t-align-hitl",
        user_text="проверь договор",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="answer",
        requires_mcp=False,
        execution_plan=ToolExecutionPlan(strategy="reason_only", requires_tool_call=False, rationale="r"),
        context_summary="s",
        untrusted_context="",
    )
    return FormatterInput(
        task_id="t-align-hitl",
        context_packet=packet,
        worker_summary="черновик",
        response_locale="ru-RU",
        requires_review=requires_review,
    )


def _aligned(*blocks: dict[str, object], title: str | None = None) -> ContentDocument:
    """A finished document that never went through a parser — the exact input of align."""
    payload = {
        "schema_version": 1,
        "locale": "ru-RU",
        "title": title,
        "blocks": list(blocks),
        "actions": [],
        "meta": {"confidence": 0.9, "requires_review": False, "source_refs": [], "interaction": "none"},
    }
    return align_formatter_meta(ContentDocument.model_validate(payload), _task())


def _assert_no_tag_markup(painted: str) -> None:
    for marker in _TAG_MARKERS:
        assert marker not in painted, f"protocol markup {marker!r} survived: {painted!r}"


# --- the alignment boundary ------------------------------------------------------


def test_a_tag_in_a_finished_document_never_reaches_plain_text() -> None:
    document = _aligned({"type": "paragraph", "text": f"Итог: {_TAG} дальше"})

    _assert_no_tag_markup(document.plain_text())
    assert "Итог:" in document.plain_text()
    assert "дальше" in document.plain_text()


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
        ({"type": "list", "style": "unordered", "items": [{"text": f"Пункт {_TAG}"}]}, "Пункт"),
    ),
)
def test_every_text_field_is_scrubbed_at_the_boundary(block: dict[str, object], expected: str) -> None:
    document = _aligned(block)

    _assert_no_tag_markup(document.plain_text())
    assert expected in document.plain_text()


def test_a_verbatim_code_block_keeps_the_literal_tag() -> None:
    """A code sample showing the markup is data: the bytes are the point (I11)."""
    body = '<hitl-action kind="confirm" label="Отправить" />'

    document = _aligned({"type": "code", "language": "html", "content": body})

    code = document.blocks[0]
    assert isinstance(code, CodeBlock)
    assert code.content == body


def test_a_block_that_was_only_the_tag_is_dropped_not_padded() -> None:
    """Nothing to show → the block goes; whitespace would fake content (050)."""
    document = _aligned(
        {"type": "paragraph", "text": _TAG},
        {"type": "paragraph", "text": "Настоящий ответ."},
    )

    assert [block.type for block in document.blocks] == ["paragraph"]
    assert document.plain_text().strip() == "Настоящий ответ."


def test_the_document_title_and_action_label_are_scrubbed_too() -> None:
    payload = {
        "schema_version": 1,
        "locale": "ru-RU",
        "title": f"Итог {_TAG}",
        "blocks": [{"type": "paragraph", "text": "Тело ответа."}],
        "actions": [{"kind": "confirm", "label": f"Отправить {_TAG}", "action_id": "a1"}],
        "meta": {"confidence": 0.9, "requires_review": False, "source_refs": [], "interaction": "confirm"},
    }

    document = align_formatter_meta(
        ContentDocument.model_validate(payload),
        _task(requires_review=True),
    )

    assert document.title is not None
    _assert_no_tag_markup(document.title)
    assert "Итог" in document.title
    assert [action.label.strip() for action in document.actions] == ["Отправить"]


def test_a_clean_document_is_returned_as_is() -> None:
    """The rule costs one dump on a clean document and rebuilds nothing (hot path)."""
    payload = {
        "schema_version": 1,
        "locale": "ru-RU",
        "title": None,
        "blocks": [{"type": "paragraph", "text": "Обычный ответ."}],
        "actions": [],
        "meta": {
            "confidence": 0.9,
            "requires_review": False,
            "source_refs": ["договор.pdf"],
            "interaction": "none",
        },
    }
    document = ContentDocument.model_validate(payload)

    aligned = align_formatter_meta(document, _task())

    assert isinstance(aligned.blocks[0], ParagraphBlock)
    assert aligned.blocks[0].text == "Обычный ответ."


def test_the_schema_parser_and_the_boundary_agree_on_the_same_payload() -> None:
    """One rule, two call sites: the boundary strips nothing the parser already removed."""
    payload = json.dumps(
        {
            "schema_version": 1,
            "locale": "ru-RU",
            "title": None,
            "blocks": [{"type": "paragraph", "text": f"Итог: {_TAG} дальше"}],
            "meta": {"confidence": 0.9, "requires_review": False, "source_refs": [], "interaction": "none"},
        },
        ensure_ascii=False,
    )

    parsed = parse_formatter_document(payload)
    aligned = align_formatter_meta(parsed, _task())

    assert aligned.plain_text() == parsed.plain_text()
    _assert_no_tag_markup(aligned.plain_text())


# --- the path that never sees a parser -------------------------------------------


def _grounded(*, claim: str, quote: str = _QUOTE) -> ContentDocument | None:
    """``grounded_render`` output for one measured finding — findings are model text."""
    finding = Finding(
        claim=claim,
        kind="fact",
        evidence=(Evidence(attachment_id=_ATTACHMENT_ID, page=1, quote=quote),),
    )
    result = WorkerResult(
        status="success",
        findings=(finding,),
        missing=(),
        coverage=Coverage(
            unit_kind="page",
            units_total=1,
            units_read=1,
            findings_total=1,
            findings_with_evidence=1,
            requirements_total=0,
            requirements_met=0,
        ),
    )
    task_input = FormatterInput(
        task_id="t-grounded-hitl",
        context_packet=ContextPacket(
            task_id="t-grounded-hitl",
            user_text="проверь договор",
            task_kind="knowledge_request",
            route="researcher",
            route_plan="answer",
            requires_mcp=False,
            execution_plan=ToolExecutionPlan(strategy="reason_only", requires_tool_call=False, rationale="r"),
            context_summary="s",
            untrusted_context="",
        ),
        worker_summary="черновик",
        worker_result=result,
        response_locale="ru-RU",
    )
    decision = GroundedAnswerPolicy.decide(
        worker_result=result,
        task_kind="knowledge_request",
        grounding="required",
        response_shape=None,
        missing=(),
    )
    return render_grounded_document(task_input, decision=decision, confidence=0.8)


def test_a_worker_finding_claim_cannot_smuggle_the_tag_into_the_answer() -> None:
    """The builder projects the claim verbatim — the boundary is what removes notation."""
    document = _grounded(claim=f"{_TAG}Срок договора истекает 31 декабря.")

    assert document is not None
    _assert_no_tag_markup(document.plain_text())
    assert "Срок договора истекает 31 декабря." in document.plain_text()


def test_the_measured_quote_survives_the_boundary_verbatim() -> None:
    """I3: ``meta.citations[].quote`` is attachment text, never rewritten for display.

    The scrub walks ``blocks``/``actions``/``title`` only. A document that quotes an
    attachment *containing* the markup must keep that quote byte-for-byte, otherwise the
    notation rule would eat evidence.
    """
    quoted = f"Пример из договора: {_TAG} и далее."
    document = _grounded(claim="В договоре есть пример разметки.", quote=quoted)

    assert document is not None
    assert [citation.quote for citation in document.meta.citations] == [quoted]
    _assert_no_tag_markup(json.dumps([block.model_dump(mode="json") for block in document.blocks], ensure_ascii=False))


def test_the_typed_preview_paints_exactly_what_the_document_carries(monkeypatch: pytest.MonkeyPatch) -> None:
    """No client scrub is relied on: the structured frames and ``result`` are the same text."""
    document = _grounded(claim=f"{_TAG}Срок договора истекает 31 декабря.")
    assert document is not None
    bridge = TurnSseBridge()
    bridge.stream_contract = "structured_incremental"
    monkeypatch.setattr(answer_delta, "get_turn_sse_bridge", lambda: bridge)

    answer_delta.emit_content_document(document)

    frames = []
    while not bridge.queue.empty():
        frames.append(bridge.queue.get_nowait())
    assert frames, "a finished document must paint at least one typed frame"
    painted = json.dumps(frames, ensure_ascii=False, default=str)
    _assert_no_tag_markup(painted)
    for block in document.blocks:
        _assert_no_tag_markup(json.dumps(block.model_dump(mode="json"), ensure_ascii=False))
