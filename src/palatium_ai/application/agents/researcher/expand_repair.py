# src/palatium_ai/application/agents/researcher/expand_repair.py

"""One expand retry + honest degraded fallback (alive expand quality).

Fits the Continuity ``transformation_budgets.expand`` overlay (6 calls / 25s), not the
base ``knowledge_request`` row: the first researcher synthesis already spent one call;
repair spends at most one more when ``headroom.calls_left >= 1``. When the budget cannot
afford the retry, degrade immediately without an LLM call.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from time import monotonic
from typing import TYPE_CHECKING

from palatium_ai.application.services.turn_budget_guard import current_turn_budget_slot, meter_from_collector
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.core.observability.turn_tokens import get_turn_token_collector
from palatium_ai.domain.policies.expand_answer import ExpandAnswerPolicy, ExpandOutcome
from palatium_ai.domain.policies.turn_budget import headroom

if TYPE_CHECKING:
    from palatium_ai.domain.agents.researcher import ResearcherOutput

logger = get_logger(__name__)

ExpandRepairCall = Callable[[str], Awaitable["ResearcherOutput"]]


def expand_requested(
    capabilities: tuple[str, ...] | list[str] | None,
    *,
    transformation: str | None = None,
) -> bool:
    """True for expand turns (capability tag and/or Continuity transformation axis)."""
    if (transformation or "").strip() == "expand":
        return True
    return "expand" in tuple(capabilities or ())


def file_body_from_fence(untrusted_context: str | None) -> str:
    """Attachment fence body for expand gating (empty when no upload)."""
    raw = (untrusted_context or "").strip()
    if not raw:
        return ""
    from palatium_ai.domain.memory.tool_output import strip_untrusted_tool_output

    body = strip_untrusted_tool_output(raw).strip()
    return body or raw


def can_afford_expand_repair() -> bool:
    """True when the bound turn budget still has room for one LLM call."""
    slot = current_turn_budget_slot()
    if slot is None or slot.budget is None:
        # Unbound tests / early path: allow the retry (Harness still gates).
        return True
    meter = meter_from_collector(get_turn_token_collector())
    return headroom(slot.budget, meter, now=monotonic()).calls_left >= 1


async def apply_expand_gate(
    *,
    output: ResearcherOutput,
    prior_answer: str | None,
    file_body: str,
    locale: str | None,
    repair_call: ExpandRepairCall | None,
    ask: str = "",
) -> tuple[ResearcherOutput, ExpandOutcome, str | None]:
    """Inspect expand quality; optionally one repair; else degrade to file quotes.

    Third return value is ``repair_kind`` when outcome is ``repaired`` (``explain`` =
    LLM second pass). Deterministic file-bound expand is its own outcome
    ``extractive`` — not counted as explanation repair.
    """
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer=prior_answer or "",
        expand_answer=output.summary or "",
        file_body=file_body,
        locale=locale,
        ask=ask,
    )
    if verdict.ok:
        agent_metrics.record_expand_outcome("ok")
        return output, "ok", None

    logger.info(
        "researcher.expand_gate_failed",
        grew=verdict.grew,
        near_duplicate=verdict.near_duplicate_of_prior,
        locale_ok=verdict.locale_ok,
        violation_count=len(verdict.violations),
        violations=list(verdict.violations),
        outside_tokens_sample=list(verdict.outside_file_tokens_sample),
    )

    if repair_call is not None and can_afford_expand_repair():
        try:
            repaired = await repair_call(verdict.repair_hint())
        except Exception:
            # LLM repair must not abort the gate — fall through to extractive /
            # degraded so expand turns still return a file-bound answer.
            logger.warning(
                "researcher.expand_repair_llm_failed",
                exc_info=True,
            )
            repaired = None
        if repaired is not None:
            repaired_verdict = ExpandAnswerPolicy.inspect(
                prior_answer=prior_answer or "",
                expand_answer=repaired.summary or "",
                file_body=file_body,
                locale=locale,
                ask=ask,
            )
            if repaired_verdict.ok:
                agent_metrics.record_expand_outcome("repaired")
                return repaired, "repaired", "explain"
            logger.info(
                "researcher.expand_repair_failed",
                violation_count=len(repaired_verdict.violations),
                violations=list(repaired_verdict.violations),
                outside_tokens_sample=list(repaired_verdict.outside_file_tokens_sample),
            )
            output = repaired

    # LLM keep inventing outside_file tokens — try a deterministic file-bound expand
    # before the honest degraded quotes marker. Rank lines by ``ask`` so a deepen on
    # «неустойка» does not dump the contract header. Extractive is a separate outcome
    # (not ``repaired``) so explain-share excludes dump-from-file answers.
    extractive = ExpandAnswerPolicy.extractive_expand(file_body, locale=locale, ask=ask)
    extractive_verdict = ExpandAnswerPolicy.inspect(
        prior_answer=prior_answer or "",
        expand_answer=extractive,
        file_body=file_body,
        locale=locale,
        ask=ask,
    )
    if extractive_verdict.ok or ExpandAnswerPolicy.is_missing_clause_answer(extractive, locale=locale):
        agent_metrics.record_expand_outcome("extractive")
        return (
            output.model_copy(
                update={
                    "summary": extractive,
                    "confidence": max(float(output.confidence or 0.0), 0.7),
                    "grounding_satisfied": True,
                }
            ),
            "extractive",
            "extractive",
        )

    degraded_text = ExpandAnswerPolicy.degraded_answer(file_body, locale=locale, ask=ask)
    # Focused / clause-N path: ``degraded_answer`` collapses to the living extractive
    # surface (no banner). Keep extractive @ ≥0.7 — clamping to 0.55 minted spurious
    # quality_review HITL («Проверьте ответ») over an honest file-bound answer.
    if not any(marker in degraded_text for marker in ExpandAnswerPolicy.degraded_markers()):
        agent_metrics.record_expand_outcome("extractive")
        return (
            output.model_copy(
                update={
                    "summary": degraded_text,
                    "confidence": max(float(output.confidence or 0.0), 0.7),
                    "grounding_satisfied": True,
                }
            ),
            "extractive",
            "extractive",
        )
    agent_metrics.record_expand_outcome("degraded")
    return (
        output.model_copy(
            update={
                "summary": degraded_text,
                "confidence": min(float(output.confidence or 0.0), 0.55),
                "grounding_satisfied": True,
            }
        ),
        "degraded",
        None,
    )


__all__ = [
    "ExpandRepairCall",
    "apply_expand_gate",
    "can_afford_expand_repair",
    "expand_requested",
    "file_body_from_fence",
]
