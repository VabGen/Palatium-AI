# tests/golden/test_p4_excision_is_extraction_only.py

"""P9 C1/C3 — P4 stops replacing the answer; the fabricated value is cut instead.

The owner named three control scenarios (P9 step 6.1):

* D05 «Анализ рисков по договору» — ``analysis``;
* D06 «Заявление на соответствие законодательству РБ» — ``legal_check``;
* D11 «Полный разбор файла» — ``analysis``.

Before the ``task_class`` axis the P4 value check replaced the *whole* answer with a
findings dump or a refusal as soon as one value looked unsourced. Those three turns then
produced a different document shape instead of the analysis that was asked for.

The golden cases drive the real synthesis seam (``mcp_outcome_to_output``) with one
fabricated IBAN in the summary. The contract they pin:

* the fabricated span is cut — for every class (a fabricated identifier is never shown);
* the model's prose survives — no findings dump, no refusal;
* the strict *findings* path (fence → measured claims) stays extraction-only, which is
  covered by ``tests/unit/test_p9_task_class_wiring.py``.

The fake harness stands in for the provider, not for the seam: prompt building, schema
parsing, measurement and the excision all run the production path.
"""

from __future__ import annotations

import json

from types import SimpleNamespace
from uuid import UUID

import pytest

from palatium_ai.application.agents.researcher.config import RESEARCHER_CONFIG
from palatium_ai.application.agents.researcher.mcp_path import McpPathDeps, mcp_outcome_to_output
from palatium_ai.application.tools.mcp import MCPToolCallOutcome
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.researcher import ResearcherInput, ResearcherOutput
from palatium_ai.domain.mcp.models import ToolExecutionPlan

_ATTACHMENT_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
_BODY = (
    "ДОГОВОР ПОСТАВКИ № ДГ-87/26\n"
    "Заказчик: ООО «Ромашка», УНП 100000001, р/с BY00UNBS00000000000000000000.\n"
    "Исполнитель: ООО «Вектор».\n"
    "Цена договора составляет 1 250 000 белорусских рублей.\n"
)
#: The model's answer: correct prose with one fabricated account number.
_SUMMARY = (
    "Заказчик — ООО «Ромашка», р/с BY99FAKE00000000000000000000. "
    "Цена — 1 250 000 белорусских рублей. Договор поставки № ДГ-87/26."
)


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


def _packet(*, user_text: str) -> ContextPacket:
    return ContextPacket(
        task_id="t-p4",
        user_text=user_text,
        task_kind="knowledge_request",
        route="researcher",
        route_plan="read then reason",
        requires_mcp=True,
        execution_plan=ToolExecutionPlan(
            strategy="retrieve_then_reason",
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
    def __init__(self) -> None:
        self.calls = 0

    async def call_llm(self, *_args: object, **_kwargs: object) -> SimpleNamespace:
        self.calls += 1
        payload = {
            "summary": _SUMMARY,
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


async def _answer(*, user_text: str, task_class: str) -> ResearcherOutput:
    output = await mcp_outcome_to_output(
        _deps(_Harness()),
        ResearcherInput(
            task_id="t-p4",
            context_packet=_packet(user_text=user_text),
            raw_user_text=user_text,
            task_class=task_class,  # type: ignore[arg-type]
            task_class_confidence=0.95,
        ),
        MCPToolCallOutcome(content=[{"type": "text", "text": _envelope(_BODY)}]),
        "platform",
        "read_attachment",
        UUID(_ATTACHMENT_ID),
    )
    assert isinstance(output.output, ResearcherOutput)
    return output.output


@pytest.mark.asyncio()
@pytest.mark.parametrize(
    "scenario,user_text,task_class",
    (
        ("d05", "проанализируй риски по договору", "analysis"),
        ("d06", "заявление на соответствие законодательству РБ", "legal_check"),
        ("d11", "сделай полный разбор файла", "analysis"),
    ),
)
async def test_a_non_extraction_answer_keeps_its_prose(scenario: str, user_text: str, task_class: str) -> None:
    answer = await _answer(user_text=user_text, task_class=task_class)

    # The fabricated value may not reach the user, whatever the class…
    assert "BY99FAKE" not in answer.summary, scenario
    # …but the model's answer is still the answer: no findings dump, no refusal.
    assert "Договор поставки № ДГ-87/26" in answer.summary, scenario
    assert "1 250 000" in answer.summary, scenario
    assert "не найдено" not in answer.summary.casefold(), scenario
    # Owner 3a/3c: the cut leaves prose, not a hole — no empty brackets, no dangling
    # separators, and every retained sentence still ends with terminal punctuation.
    for artefact in ("[]", "()", "{}", ", ,", "— ,", " ,", " .", ": .", "  "):
        assert artefact not in answer.summary, (scenario, artefact)
    assert all(sentence.rstrip().endswith((".", "!", "?")) for sentence in answer.summary.split("\n") if sentence.strip()), (
        scenario
    )


@pytest.mark.asyncio()
async def test_an_extraction_turn_keeps_its_requisites_after_excision() -> None:
    answer = await _answer(user_text="какие реквизиты договора", task_class="extraction")

    assert "BY99FAKE" not in answer.summary
    assert "ООО «Ромашка»" in answer.summary
    assert "Договор поставки № ДГ-87/26" in answer.summary
