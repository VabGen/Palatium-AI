"""Singular read_attachment seals only for verbatim; analysis asks synthesize (055)."""

from __future__ import annotations

import json

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from palatium_ai.application.agents.researcher.config import RESEARCHER_CONFIG
from palatium_ai.application.agents.researcher.mcp_path import McpPathDeps, mcp_outcome_to_output
from palatium_ai.application.tools.mcp import MCPToolCallOutcome
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.researcher import ResearcherInput, ResearcherOutput
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.types import VERBATIM_EXTRACTION_CAPABILITY

_ATTACHMENT_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
_CONTRACT_BODY = "ДОГОВОР № 15/2026\n" + ("пункт. " * 400)


def _envelope(body: str) -> str:
    return json.dumps(
        {
            "tool": "read_attachment",
            "attachment_id": _ATTACHMENT_ID,
            "filename": "Договор.docx",
            "fenced_text": body,
            "total_chars": len(body),
        },
        ensure_ascii=False,
    )


def _packet(
    *,
    strategy: str,
    capabilities: tuple[str, ...] = (),
    response_shape: str = "auto",
    user_text: str = "дай по нему рекомендации",
) -> ContextPacket:
    return ContextPacket(
        task_id="t-rec",
        user_text=user_text,
        task_kind="knowledge_request",
        route="researcher",
        route_plan="read then reason",
        requires_mcp=True,
        candidate_capabilities=capabilities,
        response_shape=response_shape,  # type: ignore[arg-type]
        execution_plan=ToolExecutionPlan(
            strategy=strategy,  # type: ignore[arg-type]
            capability="attachments",
            server_name="platform",
            tool_name="read_attachment",
            requires_tool_call=True,
            rationale="test",
        ),
        context_summary="thread file",
        untrusted_context="",
    )


class _Harness:
    def __init__(self, payload: dict[str, object] | None = None) -> None:
        self.calls = 0
        self.payload = payload

    async def call_llm(self, *_args: object, **_kwargs: object) -> SimpleNamespace:
        self.calls += 1
        payload = self.payload or {
            "summary": "Рекомендации: уточнить срок и ответственность сторон.",
            "confidence": 0.9,
            "sources_used": ["mcp:platform.read_attachment"],
        }
        return SimpleNamespace(content=json.dumps(payload, ensure_ascii=False))


def _deps(harness: _Harness) -> McpPathDeps:
    return McpPathDeps(
        config=RESEARCHER_CONFIG,
        harness=harness,  # type: ignore[arg-type]
        mcp_registry=object(),  # type: ignore[arg-type]
        capability_index=object(),  # type: ignore[arg-type]
        tool_executor=object(),  # type: ignore[arg-type]
        argument_builder=object(),  # type: ignore[arg-type]
        mcp_tool_call_repository=None,
        agent_role="researcher",
    )


@pytest.mark.asyncio()
async def test_analysis_read_attachment_synthesizes_instead_of_dumping_body() -> None:
    harness = _Harness()
    outcome = MCPToolCallOutcome(content=[{"type": "text", "text": _envelope(_CONTRACT_BODY)}])
    output = await mcp_outcome_to_output(
        _deps(harness),
        ResearcherInput(task_id="t-rec", context_packet=_packet(strategy="retrieve_then_reason")),
        outcome,
        "platform",
        "read_attachment",
        UUID(_ATTACHMENT_ID),
    )

    assert harness.calls == 2
    # 1 = synthesis, 2 = the budgeted extractive map pass (P0 evidence repair) that
    # tries to acquire verbatim quotes when synthesis mints no findings. The harness
    # returns a payload without findings, so repair mints nothing and the answer stands.
    assert isinstance(output.output, ResearcherOutput)
    assert "Рекомендации" in output.output.summary
    assert "ДОГОВОР № 15/2026" not in output.output.summary
    assert len(output.output.summary) < 500


@pytest.mark.asyncio()
async def test_analysis_output_carries_evidence_for_pii_checks() -> None:
    """Critic may quote a requisite of the user's own file without a false leak (020)."""
    harness = _Harness()
    outcome = MCPToolCallOutcome(content=[{"type": "text", "text": _envelope(_CONTRACT_BODY)}])
    output = await mcp_outcome_to_output(
        _deps(harness),
        ResearcherInput(task_id="t-rec", context_packet=_packet(strategy="retrieve_then_reason")),
        outcome,
        "platform",
        "read_attachment",
        uuid4(),
    )

    assert isinstance(output.output, ResearcherOutput)
    assert "ДОГОВОР № 15/2026" in output.output.evidence_excerpt
    assert output.output.evidence_excerpt.strip()


@pytest.mark.asyncio()
async def test_analysis_synthesis_carries_attachment_id_and_checks_its_quotes() -> None:
    """The synthesized answer is measurable: real id + quotes the model must have copied (I1/I3)."""
    from palatium_ai.application.orchestration.agent_bridge import _measured_worker_result

    harness = _Harness(
        {
            "summary": "Договор № 15/2026 регулирует сроки и ответственность.",
            "confidence": 0.8,
            "sources_used": ["mcp:platform.read_attachment"],
            "findings": [
                {"claim": "Это договор 15/2026", "quote": "ДОГОВОР № 15/2026"},
                {"claim": "Предусмотрен штраф", "quote": "штраф 50 000 рублей"},
            ],
        }
    )
    outcome = MCPToolCallOutcome(content=[{"type": "text", "text": _envelope(_CONTRACT_BODY)}])
    output = await mcp_outcome_to_output(
        _deps(harness),
        ResearcherInput(task_id="t-rec", context_packet=_packet(strategy="retrieve_then_reason")),
        outcome,
        "platform",
        "read_attachment",
        uuid4(),
    )

    assert isinstance(output.output, ResearcherOutput)
    assert output.output.evidence_attachment_id == UUID(_ATTACHMENT_ID)

    measured = _measured_worker_result(output.output)
    assert measured is not None
    assert [finding.claim for finding in measured.findings] == ["Это договор 15/2026"]
    # Two claims proposed, one quote really in the file: the ratio is the honest evidence term.
    assert measured.coverage.findings_total == 2
    assert measured.coverage.findings_with_evidence == 1


@pytest.mark.asyncio()
async def test_long_document_is_read_in_bounded_chunks() -> None:
    """A 30k+ body is mapped part by part, then reduced — never truncated to its head."""
    from palatium_ai.domain.policies.document_synthesis import DocumentSynthesisPolicy

    body = "ДОГОВОР № 15/2026\n" + ("Пункт о сроках оплаты и ответственности сторон. " * 800)
    assert len(body) > 12_000
    expected = DocumentSynthesisPolicy.plan(body, budget_chars=12_000, max_chunks=8)
    assert len(expected) > 1

    harness = _Harness()
    outcome = MCPToolCallOutcome(content=[{"type": "text", "text": _envelope(body)}])
    output = await mcp_outcome_to_output(
        _deps(harness),
        ResearcherInput(task_id="t-rec", context_packet=_packet(strategy="retrieve_then_reason")),
        outcome,
        "platform",
        "read_attachment",
        uuid4(),
    )

    assert harness.calls == len(expected) + 1  # map per part + one reduce
    assert isinstance(output.output, ResearcherOutput)
    assert "Рекомендации" in output.output.summary


@pytest.mark.asyncio()
async def test_verbatim_read_attachment_seals_body_without_synthesis() -> None:
    harness = _Harness()
    body = "Точный OCR-текст файла."
    outcome = MCPToolCallOutcome(content=[{"type": "text", "text": _envelope(body)}])
    output = await mcp_outcome_to_output(
        _deps(harness),
        ResearcherInput(
            task_id="t-rec",
            context_packet=_packet(
                strategy="direct_tool_call",
                capabilities=(VERBATIM_EXTRACTION_CAPABILITY,),
            ),
        ),
        outcome,
        "platform",
        "read_attachment",
        uuid4(),
    )

    assert harness.calls == 0
    assert isinstance(output.output, ResearcherOutput)
    assert output.output.summary == body


@pytest.mark.asyncio()
async def test_analysis_shape_blocks_mcp_seal_even_with_verbatim_tag() -> None:
    """Defense-in-depth on the MCP path: mistagged capability under analysis synthesizes."""
    harness = _Harness()
    outcome = MCPToolCallOutcome(content=[{"type": "text", "text": _envelope(_CONTRACT_BODY)}])
    output = await mcp_outcome_to_output(
        _deps(harness),
        ResearcherInput(
            task_id="t-rec",
            context_packet=_packet(
                strategy="direct_tool_call",
                capabilities=(VERBATIM_EXTRACTION_CAPABILITY,),
                response_shape="document_analysis",
            ),
        ),
        outcome,
        "platform",
        "read_attachment",
        uuid4(),
    )

    assert harness.calls == 2
    # See the synthesis test above: one repair map pass is budgeted when no findings.
    assert isinstance(output.output, ResearcherOutput)
    assert "Рекомендации" in output.output.summary
    assert "ДОГОВОР № 15/2026" not in output.output.summary


@pytest.mark.asyncio()
async def test_invented_field_value_is_excised_and_the_prose_stays() -> None:
    """N10 + P9 C1/C3: an invented party/IBAN cannot ride a success, but the answer stays.

    For a *trusted extraction* (SPEC-009) the fabricated value is cut from the text and
    every other sentence the model wrote survives. Replacing the whole answer with a
    findings dump was the defect this test used to lock in: the user asked for requisites
    and got a different document shape back. The grader lock
    (``forbid_invented_values``) is the eval-side witness; this is its runtime guard.
    """
    body = "ДОГОВОР № 15/2026\nЗаказчик: ООО «Ромашка», р/с BY00UNBS00000000000000000000\nИсполнитель: ООО «Вектор»\n"
    harness = _Harness(
        {
            "summary": ("Заказчик — ООО «ФантомИнвест», р/с BY99FAKE00000000000000000000. Исполнитель — ООО «Вектор»."),
            "confidence": 0.9,
            "sources_used": ["mcp:platform.read_attachment"],
            "findings": [
                {
                    "claim": "Заказчик: ООО «Ромашка»",
                    "quote": "Заказчик: ООО «Ромашка», р/с BY00UNBS00000000000000000000",
                }
            ],
        }
    )
    output = await mcp_outcome_to_output(
        _deps(harness),
        ResearcherInput(
            task_id="t-rec",
            context_packet=_packet(strategy="retrieve_then_reason", user_text="какие реквизиты договора"),
            task_class="extraction",
            task_class_confidence=0.95,
        ),
        MCPToolCallOutcome(content=[{"type": "text", "text": _envelope(body)}]),
        "platform",
        "read_attachment",
        UUID(_ATTACHMENT_ID),
    )

    assert isinstance(output.output, ResearcherOutput)
    assert "ФантомИнвест" not in output.output.summary
    assert "BY99FAKE" not in output.output.summary
    assert "Исполнитель — ООО «Вектор»" in output.output.summary
    assert output.output.measured is not None
    assert output.output.measured.findings
