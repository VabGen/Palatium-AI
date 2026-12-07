"""P7 step 2 — the shape label must not rewrite what was measured (owner 2026-12-06).

H7 (dev `requisites_*`) went 5/5 -> 0/5 after step 2 while every other dev case held. The
cause was the intent classifier's ``response_shape`` label (``auto`` -> ``inventory`` at the
same ``prompt_version``), not the A4 gate: the H7 path never traverses the gate branch
(``clarification.py:121``), so the measurement that turned RED was presentation.

This test pins the boundary the owner asked for:

* the *measured values* — every ``Finding.claim`` the worker produced — reach the rendered
  document identically under all six shape labels (``auto``, ``comparison_table``,
  ``document_analysis``, ``inventory``, ``plan``, ``prose``);
* the *answer header* (the verdict line «Подтверждённых пунктов: N») is identical too;
* only chrome may differ, and the one difference we know is asserted explicitly instead of
  being hidden: ``inventory``/``prose`` paint no section heading, the other labels paint
  «Факты». Taking the heading from the data (e.g. «Стороны») is step 6 (G) and is not
  implemented here.

If a future change makes a shape label change the values or the header, this test fails with
a printed diff of the two projections instead of a bare assertion.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from palatium_ai.application.agents.formatter.grounded_render import render_grounded_document
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.evidence import Coverage, Evidence, Finding, WorkerResult
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import ContentDocument, HeadingBlock, ListBlock, ParagraphBlock, TableBlock
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.grounded_answer import GroundedAnswerPolicy
from palatium_ai.domain.types.axes import ResponseShape

_ATTACHMENT_ID = uuid4()
_QUOTE_SELLER = "Поставщик: ООО «Вектр», УНП 190000001"
_QUOTE_BUYER = "Покупатель: ООО «Ромашка», УНП 190000002"

SHAPES: tuple[ResponseShape, ...] = (
    "auto",
    "comparison_table",
    "document_analysis",
    "inventory",
    "plan",
    "prose",
)


def _finding(claim: str, quote: str) -> Finding:
    return Finding(
        claim=claim,
        kind="fact",
        evidence=(Evidence(attachment_id=_ATTACHMENT_ID, page=1, quote=quote),),
    )


def _worker() -> WorkerResult:
    findings = (
        _finding("Поставщик: ООО «Вектр», УНП 190000001", _QUOTE_SELLER),
        _finding("Покупатель: ООО «Ромашка», УНП 190000002", _QUOTE_BUYER),
    )
    return WorkerResult(
        status="success",
        findings=findings,
        coverage=Coverage(
            unit_kind="page",
            units_total=1,
            units_read=1,
            findings_total=len(findings),
            findings_with_evidence=len(findings),
            requirements_total=0,
            requirements_met=0,
        ),
    )


def _task(shape: ResponseShape) -> FormatterInput:
    return FormatterInput(
        task_id="t-shape",
        context_packet=ContextPacket(
            task_id="t-shape",
            user_text="кто стороны договора",
            task_kind="knowledge_request",
            route="researcher",
            route_plan="answer",
            requires_mcp=False,
            execution_plan=ToolExecutionPlan(strategy="reason_only", requires_tool_call=False, rationale="r"),
            context_summary="s",
            response_shape=shape,
        ),
        worker_summary="черновик воркера",
        worker_result=_worker(),
        worker_missing=(),
        response_locale="ru-RU",
        requires_review=False,
    )


def _render(shape: ResponseShape) -> ContentDocument:
    task_input = _task(shape)
    decision = GroundedAnswerPolicy.decide(
        worker_result=task_input.worker_result,
        task_kind=task_input.context_packet.task_kind,
        grounding="required",
        response_shape=shape,
        missing=(),
    )
    document = render_grounded_document(task_input, decision=decision, confidence=0.8)
    assert document is not None
    return document


def _header(document: ContentDocument) -> str:
    first = document.blocks[0]
    assert isinstance(first, ParagraphBlock), f"answer header must open the document, got {first.type}"
    return first.text


def _values(document: ContentDocument) -> tuple[str, ...]:
    """Measured values, normalized so a paragraph and a list row compare equal.

    A row may carry its label in ``ListItem.emphasis`` (the mechanical restructure moves
    ``Label: value`` there), so the pair is re-joined before comparison.
    """
    out: list[str] = []
    for block in document.blocks:
        if isinstance(block, ParagraphBlock) and not block.text.startswith("Подтверждённых пунктов"):
            out.append(block.text.strip())
        elif isinstance(block, ListBlock):
            out.extend(f"{item.emphasis}: {item.text}".strip() if item.emphasis else item.text.strip() for item in block.items)
        elif isinstance(block, TableBlock):
            out.extend(" | ".join(block.columns))
            out.extend(" | ".join(row) for row in block.rows)
    return tuple(sorted(out))


def _headings(document: ContentDocument) -> tuple[str, ...]:
    return tuple(block.text for block in document.blocks if isinstance(block, HeadingBlock))


def test_shape_label_never_changes_measured_values() -> None:
    expected = _values(_render("auto"))
    diff: list[str] = []
    for shape in SHAPES:
        got = _values(_render(shape))
        if got != expected:
            diff.append(f"  {shape}: {got!r}")
    assert not diff, "response_shape changed the measured values:\n" + "\n".join(diff) + f"\n  auto: {expected!r}"


def test_shape_label_never_changes_the_answer_header() -> None:
    expected = _header(_render("auto"))
    diff = [f"  {shape}: {_header(_render(shape))!r}" for shape in SHAPES if _header(_render(shape)) != expected]
    assert not diff, "response_shape changed the answer header:\n" + "\n".join(diff) + f"\n  auto: {expected!r}"


def test_only_section_chrome_differs_between_shapes() -> None:
    """The known, accepted difference: catalogue/prose paint no «Факты» heading.

    Anything else (a different heading text, a lost value, an extra sentence) fails here,
    so the tolerance for chrome cannot quietly grow into a tolerance for content.
    """
    headed = {shape for shape in SHAPES if _headings(_render(shape))}
    unheaded = set(SHAPES) - headed
    assert unheaded == {"inventory", "prose"}, f"unexpected chrome split: headed={sorted(headed)}"
    for shape in headed:
        assert _headings(_render(shape)) == ("Факты",), f"{shape} painted an unexpected heading"


@pytest.mark.parametrize("shape", SHAPES)
def test_every_measured_value_is_present_in_the_rendered_text(shape: ResponseShape) -> None:
    """I1 on the presentation side, independent of the label: no value is dropped."""
    text = "\n".join(_values(_render(shape)))
    for needle in ("ООО «Вектр»", "УНП 190000001", "ООО «Ромашка»", "УНП 190000002"):
        assert needle in text
