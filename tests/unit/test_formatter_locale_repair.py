"""Locale repair: a broken rewrite must not cost a valid answer, and it sees GFM (F1, F2).

Two defects pinned here:

* **F1** — ``maybe_repair_locale`` parsed the model's rewrite inside the same ``try`` as
  generation. A parse error escaped, the caller's ``except PARSE_ERRORS`` turned the turn
  into ``failure_or_fallback``, and the *valid* document the turn already had was dropped
  for a cosmetic locale mismatch. The repair now keeps the last valid document and counts
  ``palatium_formatter_locale_repair_total{outcome="failed_kept_document"}``.
* **F2** — the repair prompt asks for a Markdown rewrite but used to receive
  ``document.plain_text()``: a table arrived as ``a | b`` lines and a kv panel as
  ``Label: value``. The document's GFM projection is sent instead, so structure survives.

The round-trip test is the contract: parse(render(document)) must still contain the
table and the kv block with the same measured values.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from palatium_ai.application.agents.formatter import repair
from palatium_ai.application.agents.formatter.config import FORMATTER_CONFIG
from palatium_ai.application.agents.formatter.document_markdown import document_to_markdown
from palatium_ai.application.agents.formatter.markdown_parser import markdown_to_content_document
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import (
    ContentDocument,
    DocumentMeta,
    HeadingBlock,
    KeyValueBlock,
    ParagraphBlock,
    TableBlock,
)
from palatium_ai.domain.content.content_document import KeyValueItem
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion
from palatium_ai.domain.mcp.models import ToolExecutionPlan

if TYPE_CHECKING:
    from pydantic import BaseModel

    from palatium_ai.domain.agents.agent_config import AgentConfig
    from palatium_ai.domain.llm.models import LLMResponseFormat

_TABLE = TableBlock(
    columns=("Пункт", "Срок"),
    rows=(("Оплата", "5 дней"),),
)
_KV = KeyValueBlock(
    items=(
        KeyValueItem(label="Заказчик", value="ООО Ромашка"),
        KeyValueItem(label="Сумма", value="100 000 ₽"),
    ),
)


class _StubHarness:
    """Records every call; returns scripted completions (only ``call_llm`` is used)."""

    def __init__(self, responses: list[LLMCompletion]) -> None:
        self._responses = list(responses)
        self.calls: list[list[ChatMessage]] = []

    async def call_llm(
        self,
        config: AgentConfig,
        messages: list[ChatMessage],
        *,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        max_tokens: int | None = None,
        verbosity: object = None,
    ) -> LLMCompletion:
        _ = config, response_format, response_model, max_tokens, verbosity
        self.calls.append(list(messages))
        return self._responses.pop(0)


def _task(*, locale: str = "en-US", provenance: str = "verified") -> FormatterInput:
    return FormatterInput(
        task_id="t-locale-repair",
        context_packet=ContextPacket(
            task_id="t-locale-repair",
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
        worker_summary="draft",
        response_locale=locale,
        provenance=provenance,  # type: ignore[arg-type]
    )


def _russian_document() -> ContentDocument:
    """Valid Russian document; the turn's pin is English, so the repair is attempted."""
    return ContentDocument(
        schema_version=1,
        locale="ru-RU",
        title=None,
        blocks=(
            HeadingBlock(level=2, text="Сводка"),
            ParagraphBlock(text="Договор действует одиннадцать месяцев."),
            _TABLE,
            _KV,
        ),
        actions=(),
        meta=DocumentMeta(confidence=0.8),
    )


# --- F2: the repair input is the document's GFM, not its plain text -------------------


def test_document_markdown_round_trips_table_and_kv() -> None:
    """F2 contract: a table and a kv panel survive render → parse unchanged."""
    markdown = document_to_markdown(_russian_document())

    parsed = markdown_to_content_document(markdown, _task(locale="ru-RU"))

    tables = [block for block in parsed.blocks if isinstance(block, TableBlock)]
    kv_blocks = [block for block in parsed.blocks if isinstance(block, KeyValueBlock)]
    assert len(tables) == 1, markdown
    assert tables[0].columns == _TABLE.columns
    assert tables[0].rows == _TABLE.rows
    assert len(kv_blocks) == 1, markdown
    assert kv_blocks[0].items == _KV.items


@pytest.mark.asyncio()
async def test_locale_repair_sends_gfm_not_flattened_plain_text() -> None:
    """Mutation: restore ``current.plain_text()`` and the pipe table / kv markers vanish."""
    harness = _StubHarness([LLMCompletion(content="## Facts\n\nDone.", model="test")])
    document = _russian_document()

    await repair.maybe_repair_locale(
        harness=harness,  # type: ignore[arg-type]
        config=FORMATTER_CONFIG,
        messages=[ChatMessage(role="user", content="format this")],
        document=document,
        task_input=_task(),
        max_tokens=1_024,
    )

    assistant_turn = harness.calls[0][1]
    assert assistant_turn.role == "assistant"
    sent = assistant_turn.content
    assert "| Пункт | Срок |" in sent, "the table header must reach the repair as GFM"
    assert "| --- | --- |" in sent, "a table without its separator reparses as prose"
    assert "- **Заказчик:** ООО Ромашка" in sent, "the kv panel must keep its label marker"
    assert sent != document.plain_text(), "plain_text() was the defect this test pins"


# --- F1: a failed rewrite keeps the last valid document -------------------------------


@pytest.mark.asyncio()
async def test_the_mismatch_log_reports_the_language_of_the_answer() -> None:
    """The log must name the language the model *wrote*, not the pinned ``document.locale``.

    ``align_formatter_meta`` runs before the repair and writes the turn's pin into
    ``document.locale``, so logging that field printed ``document_locale=en-US`` over a
    Russian body — the one question the line exists to answer ("which language did the
    model actually use?") was unanswerable. Mutation: log ``document.locale`` again and
    this reads ``en-US`` for a Russian document.
    """
    from structlog.testing import capture_logs

    harness = _StubHarness([LLMCompletion(content="## Facts\n\nDone.", model="test")])

    with capture_logs() as logs:
        await repair.maybe_repair_locale(
            harness=harness,  # type: ignore[arg-type]
            config=FORMATTER_CONFIG,
            messages=[ChatMessage(role="user", content="format this")],
            document=_russian_document(),  # locale="ru-RU", Russian prose
            task_input=_task(locale="en-US"),
            max_tokens=1_024,
        )

    mismatch = next(entry for entry in logs if entry["event"] == "formatter locale mismatch, attempting repair")
    assert mismatch["response_locale"] == "en-US"
    assert mismatch["document_lang"] == "ru", "the prose is Russian; the pin is not evidence"
    assert "document_locale" not in mismatch


@pytest.mark.asyncio()
async def test_locale_repair_parse_error_keeps_the_valid_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mutation: drop the ``try/except PARSE_ERRORS`` and this raises instead of returning."""
    from palatium_ai.core.observability.metrics import agent_metrics

    def _raise(_raw: str, _task_input: FormatterInput) -> ContentDocument:
        raise ValueError("broken rewrite")

    monkeypatch.setattr(repair, "markdown_to_content_document", _raise)
    harness = _StubHarness([LLMCompletion(content="Битый ответ", model="test")])
    document = _russian_document()
    before = agent_metrics.formatter_locale_repair_count("failed_kept_document")

    returned = await repair.maybe_repair_locale(
        harness=harness,  # type: ignore[arg-type]
        config=FORMATTER_CONFIG,
        messages=[ChatMessage(role="user", content="format this")],
        document=document,
        task_input=_task(),
        max_tokens=1_024,
    )

    assert returned is document, "the valid document must be returned, not discarded"
    assert agent_metrics.formatter_locale_repair_count("failed_kept_document") == before + 1


# --- Q1: the closed outcome counter is the only repair signal -------------------------


@pytest.mark.asyncio()
async def test_locale_repair_counts_a_successful_repair() -> None:
    """A rewrite whose prose is in the pinned locale is ``repaired``, not ``failed``."""
    from palatium_ai.core.observability.metrics import agent_metrics

    harness = _StubHarness([LLMCompletion(content="## Facts\n\nContract runs eleven months.", model="test")])
    before = agent_metrics.formatter_locale_repair_count("repaired")

    returned = await repair.maybe_repair_locale(
        harness=harness,  # type: ignore[arg-type]
        config=FORMATTER_CONFIG,
        messages=[ChatMessage(role="user", content="format this")],
        document=_russian_document(),
        task_input=_task(locale="en-US"),
        max_tokens=1_024,
    )

    assert returned.locale != "ru-RU", "the repaired document must not keep the old locale"
    assert agent_metrics.formatter_locale_repair_count("repaired") == before + 1


@pytest.mark.asyncio()
async def test_locale_repair_exhausted_counts_failed_kept_document() -> None:
    """A rewrite that never reaches the pinned locale is a failed repair, not a success."""
    from palatium_ai.core.observability.metrics import agent_metrics

    response = LLMCompletion(content="## Факты\n\nГотово.", model="test")
    harness = _StubHarness([response for _ in range(repair.LOCALE_REPAIR_ATTEMPTS)])
    document = _russian_document()
    before = agent_metrics.formatter_locale_repair_count("failed_kept_document")

    returned = await repair.maybe_repair_locale(
        harness=harness,  # type: ignore[arg-type]
        config=FORMATTER_CONFIG,
        messages=[ChatMessage(role="user", content="format this")],
        document=document,
        task_input=_task(locale="en-US"),
        max_tokens=1_024,
    )

    assert returned is not document, "the last parsed candidate is kept — it is still valid"
    assert agent_metrics.formatter_locale_repair_count("failed_kept_document") == before + 1


@pytest.mark.asyncio()
async def test_locale_repair_budget_skip_counts_skipped_and_keeps_node_metric(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``skipped_budget`` is its own series; the existing node-execution metric stays."""
    from palatium_ai.core.observability.metrics import agent_metrics

    monkeypatch.setattr(repair, "hop_skip_repairs", lambda: True)
    document = _russian_document()
    repairs_before = agent_metrics.formatter_locale_repair_count("skipped_budget")
    nodes_before = agent_metrics.node_execution_count("formatter", "hop_budget_skip_locale_repair")

    returned = await repair.maybe_repair_locale_gated(
        harness=_StubHarness([]),  # type: ignore[arg-type]
        config=FORMATTER_CONFIG,
        messages=[ChatMessage(role="user", content="format this")],
        document=document,
        task_input=_task(locale="en-US"),
        max_tokens=1_024,
        agent_role="formatter",
    )

    assert returned is document
    assert agent_metrics.formatter_locale_repair_count("skipped_budget") == repairs_before + 1
    assert agent_metrics.node_execution_count("formatter", "hop_budget_skip_locale_repair") == nodes_before + 1
