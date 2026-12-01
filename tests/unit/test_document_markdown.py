"""``document_to_markdown``: the repair must receive the document's own GFM (F2).

Locale repair asks the model for a Markdown rewrite, so what it sends has to survive
``markdown_to_content_document`` back into the same typed blocks. Table and kv are the
contract F2 was opened for; the rest of this file pins the exact boundary — what
round-trips, and what the projector *deliberately* downgrades because GFM has no
representation for it (a chart becomes a table, a widget a text line, a one-step
timeline a paragraph).

Writing the downgrades down is the point: ``repair.py`` refuses to send a document that
carries a chart or a widget at all (``skipped_unsupported_block``), so a future change to
these projections must fail here instead of silently changing repair quality.
"""

from __future__ import annotations

from palatium_ai.application.agents.formatter.document_markdown import document_to_markdown
from palatium_ai.application.agents.formatter.markdown_parser import markdown_to_content_document
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import (
    CalloutBlock,
    ChartBlock,
    CodeBlock,
    ContentBlock,
    ContentDocument,
    DividerBlock,
    DocumentMeta,
    FormulaBlock,
    HeadingBlock,
    ListBlock,
    ListItem,
    ParagraphBlock,
    StepItem,
    StepsBlock,
    TableBlock,
    WidgetBlock,
)
from palatium_ai.domain.content.content_document import ChartSeries
from palatium_ai.domain.mcp.models import ToolExecutionPlan


def _task() -> FormatterInput:
    return FormatterInput(
        task_id="t-document-markdown",
        context_packet=ContextPacket(
            task_id="t-document-markdown",
            user_text="проверь договор",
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
            response_shape="auto",
        ),
        worker_summary="draft",
        response_locale="ru-RU",
    )


def _round_trip(*blocks: ContentBlock) -> tuple[ContentBlock, ...]:
    document = ContentDocument(
        schema_version=1,
        locale="ru-RU",
        title=None,
        blocks=blocks,
        actions=(),
        meta=DocumentMeta(confidence=0.8),
    )
    return markdown_to_content_document(document_to_markdown(document), _task()).blocks


def test_a_heading_keeps_its_level_and_icon() -> None:
    (heading,) = _round_trip(HeadingBlock(level=2, text="Сводка", icon="info"))

    assert isinstance(heading, HeadingBlock)
    assert (heading.level, heading.text, heading.icon) == (2, "Сводка", "info")


def test_a_paragraph_keeps_its_icon() -> None:
    (paragraph,) = _round_trip(ParagraphBlock(text="Договор действует.", icon="check"))

    assert isinstance(paragraph, ParagraphBlock)
    assert (paragraph.text, paragraph.icon) == ("Договор действует.", "check")


def test_a_nested_list_keeps_levels_and_emphasis() -> None:
    (parsed,) = _round_trip(
        ListBlock(
            style="unordered",
            items=(
                ListItem(text="a"),
                ListItem(text="b", level=1),
                ListItem(text="c", level=2, emphasis="важно"),
            ),
        )
    )

    assert isinstance(parsed, ListBlock)
    assert parsed.style == "unordered"
    assert [(item.text, item.level, item.emphasis) for item in parsed.items] == [
        ("a", 0, None),
        ("b", 1, None),
        ("c", 2, "важно"),
    ]


def test_an_ordered_list_stays_ordered() -> None:
    (parsed,) = _round_trip(
        ListBlock(style="ordered", items=(ListItem(text="раз"), ListItem(text="два"))),
    )

    assert isinstance(parsed, ListBlock)
    assert parsed.style == "ordered"
    assert [item.text for item in parsed.items] == ["раз", "два"]


def test_a_two_step_timeline_round_trips_as_steps() -> None:
    (parsed,) = _round_trip(
        StepsBlock(
            items=(
                StepItem(title="Шаг 1", body="сделать"),
                StepItem(title="Шаг 2", body="проверить"),
            )
        )
    )

    assert isinstance(parsed, StepsBlock)
    assert [(item.title, item.body) for item in parsed.items] == [
        ("Шаг 1", "сделать"),
        ("Шаг 2", "проверить"),
    ]


def test_a_one_step_timeline_downgrades_to_a_paragraph() -> None:
    """GFM has no one-step form: ``_try_parse_steps`` requires two.

    This is the contract recorded in ``MASTER_PLAN §3.2`` — repair can lower a one-step
    ``StepsBlock`` to a paragraph. It is *not* a chart/widget case: the text survives, so
    the repair still runs; only the step chrome is lost.
    """
    (parsed,) = _round_trip(StepsBlock(items=(StepItem(title="Шаг", body="сделать"),)))

    assert not isinstance(parsed, StepsBlock)
    assert isinstance(parsed, ParagraphBlock)
    assert "сделать" in parsed.text


def test_a_callout_keeps_tone_title_body_and_icon() -> None:
    (parsed,) = _round_trip(
        CalloutBlock(tone="warning", title="Внимание", body="строка1\nстрока2", icon="warning"),
    )

    assert isinstance(parsed, CalloutBlock)
    assert (parsed.tone, parsed.title, parsed.body, parsed.icon) == (
        "warning",
        "Внимание",
        "строка1\nстрока2",
        "warning",
    )


def test_a_code_block_keeps_its_language_and_body() -> None:
    (parsed,) = _round_trip(CodeBlock(language="python", content="x = 1\ny = 2"))

    assert isinstance(parsed, CodeBlock)
    assert (parsed.language, parsed.content, parsed.filename) == ("python", "x = 1\ny = 2", None)


def test_a_code_block_keeps_its_filename() -> None:
    (parsed,) = _round_trip(
        CodeBlock(language="python", content="x = 1\ny = 2", filename="demo.py")
    )

    assert isinstance(parsed, CodeBlock)
    assert (parsed.language, parsed.content, parsed.filename) == (
        "python",
        "x = 1\ny = 2",
        "demo.py",
    )


def test_a_formula_survives() -> None:
    (parsed,) = _round_trip(FormulaBlock(latex="E = mc^2"))

    assert isinstance(parsed, FormulaBlock)
    assert parsed.latex == "E = mc^2"


def test_a_table_cell_escapes_a_pipe_and_flattens_a_newline() -> None:
    """A pipe must not split the row; a newline cannot exist in a GFM cell at all."""
    (parsed,) = _round_trip(
        TableBlock(columns=("Пункт", "Срок"), rows=(("Оплата|сразу", "5\nдней"),)),
    )

    assert isinstance(parsed, TableBlock)
    assert parsed.columns == ("Пункт", "Срок")
    assert parsed.rows == (("Оплата|сразу", "5 дней"),)


def test_a_chart_keeps_its_numbers_as_a_table() -> None:
    """The chart *type* does not survive GFM; its measurements do — that is why repair
    refuses such a document rather than sending it (``skipped_unsupported_block``).
    """
    parsed = _round_trip(
        ChartBlock(
            kind="bar",
            title="Динамика",
            labels=("Q1", "Q2"),
            series=(ChartSeries(name="A", values=(1.0, 2.5)),),
        )
    )

    assert not any(isinstance(block, ChartBlock) for block in parsed)
    tables = [block for block in parsed if isinstance(block, TableBlock)]
    assert len(tables) == 1
    # The chart's label column has no header; the parser keeps a blank spacer cell.
    assert tables[0].columns[0].strip() == ""
    assert tables[0].columns[1] == "A"
    assert tables[0].rows == (("Q1", "1"), ("Q2", "2.5"))


def test_a_widget_keeps_its_href_as_text() -> None:
    """A widget is an opaque ref: only its label and href can be projected."""
    parsed = _round_trip(
        WidgetBlock(kind="table", ref_id="w-1", title="Таблица", href="https://example.com/x"),
    )

    assert not any(isinstance(block, WidgetBlock) for block in parsed)
    (paragraph,) = parsed
    assert isinstance(paragraph, ParagraphBlock)
    assert paragraph.text == "Таблица: https://example.com/x"


def test_a_divider_survives() -> None:
    (parsed,) = _round_trip(DividerBlock())

    assert isinstance(parsed, DividerBlock)
