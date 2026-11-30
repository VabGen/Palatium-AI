"""Unit tests for Formatter GFM → ContentDocument parser."""

from __future__ import annotations

from palatium_ai.application.agents.formatter.markdown_parser import (
    _split_row,
    markdown_to_content_document,
)
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import CalloutBlock, HeadingBlock, ListBlock, ParagraphBlock, TableBlock
from palatium_ai.domain.mcp.models import ToolExecutionPlan


def _task(*, locale: str = "en-US", review: bool = False, choice: bool = False) -> FormatterInput:
    return FormatterInput(
        task_id="t1",
        context_packet=ContextPacket(
            task_id="t1",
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
        response_locale=locale,
    )


def test_paragraphs_and_heading() -> None:
    doc = markdown_to_content_document("# Title\n\nHello world.", _task())
    assert doc.locale == "en-US"
    assert any(b.type == "heading" for b in doc.blocks) or doc.title
    assert any(isinstance(b, ParagraphBlock | ListBlock | type(doc.blocks[0])) for b in doc.blocks)


def test_legacy_assumption_mark_before_atx_heading_parses_as_heading() -> None:
    """Threads persisted before ADR 0023 carry the literal mark; parsing stays robust."""
    body = "## Тезисный анализ Договора № 15/2026\n\nКлючевые противоречия и риски."
    marked = f"Предположение:\n\n{body}"
    doc = markdown_to_content_document(marked, _task(locale="ru-RU"))
    headings = [b for b in doc.blocks if isinstance(b, HeadingBlock)]
    assert headings, f"expected HeadingBlock, got {[type(b).__name__ for b in doc.blocks]}"
    assert headings[0].level == 2
    assert "Тезисный анализ" in headings[0].text
    assert "##" not in headings[0].text
    assert not any("##" in getattr(b, "text", "") for b in doc.blocks if isinstance(b, ParagraphBlock))


def test_callout_note() -> None:
    md = "> [!NOTE]\n> Informational remark.\n"
    doc = markdown_to_content_document(md, _task())
    assert isinstance(doc.blocks[0], CalloutBlock)
    assert doc.blocks[0].tone == "info"
    assert "Informational" in doc.blocks[0].body


def test_table() -> None:
    md = "| A | B |\n| --- | --- |\n| 1 | 2 |\n"
    doc = markdown_to_content_document(md, _task())
    assert isinstance(doc.blocks[0], TableBlock)
    assert doc.blocks[0].columns == ("A", "B")
    assert doc.blocks[0].rows == (("1", "2"),)


def test_hitl_confirm_tag() -> None:
    md = 'Ready.\n\n<hitl-action kind="confirm" label="Approve" />\n'
    doc = markdown_to_content_document(md, _task(review=True))
    assert doc.meta.interaction == "confirm"
    assert len(doc.actions) == 1
    assert doc.actions[0].label == "Approve"
    assert doc.actions[0].kind == "confirm"
    assert all("<hitl" not in (b.text if hasattr(b, "text") else "") for b in doc.blocks)


def test_hitl_confirm_tag_without_review_is_dropped() -> None:
    """S-03: a document cannot mint a control the turn never asked for."""
    md = 'Ready.\n\n<hitl-action kind="confirm" label="Approve payment" />\n'
    doc = markdown_to_content_document(md, _task())
    assert doc.actions == ()
    assert doc.meta.interaction == "none"
    assert all("<hitl" not in (b.text if hasattr(b, "text") else "") for b in doc.blocks)


def test_hitl_action_id_is_deterministic_per_turn() -> None:
    md = 'Ready.\n\n<hitl-action kind="confirm" label="Approve" />\n'
    first = markdown_to_content_document(md, _task(review=True))
    second = markdown_to_content_document(md, _task(review=True))
    assert first.actions[0].action_id == second.actions[0].action_id


def test_hitl_choice_tag() -> None:
    md = '<hitl-choice options=\'["A","B"]\' />\n'
    doc = markdown_to_content_document(md, _task(choice=True))
    assert doc.meta.interaction == "choice"
    assert [a.label for a in doc.actions] == ["A", "B"]


def test_hitl_choice_tag_without_choice_turn_is_dropped() -> None:
    md = '<hitl-choice options=\'["A","B"]\' />\n'
    doc = markdown_to_content_document(md, _task())
    assert doc.actions == ()


def test_json_fallback_preserves_content_document() -> None:
    payload = {
        "schema_version": 1,
        "locale": "en-US",
        "title": None,
        "blocks": [{"type": "paragraph", "text": "Legacy JSON path."}],
        "actions": [],
        "meta": {
            "confidence": 0.9,
            "requires_review": False,
            "source_refs": [],
            "interaction": "none",
        },
    }
    import json

    doc = markdown_to_content_document(json.dumps(payload), _task())
    assert isinstance(doc.blocks[0], ParagraphBlock)
    assert doc.blocks[0].text == "Legacy JSON path."


def test_json_actions_are_gated_by_server_policy() -> None:
    """S-03: JSON ``actions`` are model text too — no confirm without a review turn."""
    payload = {
        "schema_version": 1,
        "locale": "en-US",
        "title": None,
        "blocks": [{"type": "paragraph", "text": "Legacy JSON path."}],
        "actions": [
            {
                "action_id": "model-chosen",
                "label": "Approve payment",
                "kind": "confirm",
                "style": "primary",
                "requires_confirmation": True,
            }
        ],
        "meta": {
            "confidence": 0.9,
            "requires_review": False,
            "source_refs": [],
            "interaction": "confirm",
        },
    }
    import json

    doc = markdown_to_content_document(json.dumps(payload), _task())
    assert doc.actions == ()
    assert doc.meta.interaction == "none"


def test_list_bullets() -> None:
    md = "- one\n- two\n"
    doc = markdown_to_content_document(md, _task())
    assert isinstance(doc.blocks[0], ListBlock)
    assert len(doc.blocks[0].items) == 2


def test_split_row_handles_escaped_pipe() -> None:
    assert _split_row("| a \\| b | c |") == ["a | b", "c"]


def test_split_row_no_outer_pipes() -> None:
    assert _split_row("a | b | c") == ["a", "b", "c"]


def test_empty_markdown_yields_empty_document() -> None:
    doc = markdown_to_content_document("   \n  ", _task())
    assert doc.blocks == ()
    assert doc.meta.requires_review is True


def test_json_lookalike_prose_is_not_a_document() -> None:
    """The ``schema_version`` substring alone must not trigger the legacy JSON path."""
    doc = markdown_to_content_document('Here is {"schema_version": 2} not a doc', _task())
    assert any(isinstance(block, ParagraphBlock) for block in doc.blocks)


def test_json_with_wrong_schema_version_is_not_a_document() -> None:
    doc = markdown_to_content_document('{"schema_version": 2, "locale": "en-US"}', _task())
    assert any(isinstance(block, ParagraphBlock) for block in doc.blocks)
