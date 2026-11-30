# src/palatium_ai/application/agents/formatter/fallback.py

"""Formatter hard-failure and deterministic emergency emit."""

from __future__ import annotations

from typing import Any

from palatium_ai.application.agents.formatter.config import REVIEW_CONFIDENCE_CAP
from palatium_ai.application.agents.formatter.deterministic import aligned_document_from_source
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.formatter import FORMATTER_OUTPUT_INVALID, FormatterInput
from palatium_ai.domain.agents.messages import AgentInput, AgentOutput
from palatium_ai.domain.content import ContentDocument
from palatium_ai.domain.content.content_document import DocumentMeta
from palatium_ai.domain.policies.locale import ReplyLocalePolicy
from palatium_ai.domain.policies.untrusted_envelope import UntrustedEnvelopePolicy

logger = get_logger(__name__)


def invalid_output(*, input: AgentInput, task_input: FormatterInput, agent_role: str) -> AgentOutput:
    """Model output that stays invalid after repair is a failure, not a synthetic document.

    ``logger.error``, not ``logger.exception``: this function is not called from an
    ``except`` block, so structlog would record an empty ``exc_info`` and the level would
    promise a traceback that does not exist (C15).
    """
    logger.error("formatter document invalid after repair", task_id=str(input.task_id))
    agent_metrics.record_error(agent_role, "llm_stage_failure")
    return AgentOutput(
        task_id=input.task_id,
        status="failure",
        confidence=0.0,
        output=empty_document(task_input.response_locale),
        error_message=FORMATTER_OUTPUT_INVALID,
    )


def failure_or_fallback(
    *,
    input: AgentInput,
    task_input: FormatterInput,
    user_payload: dict[str, Any],
    max_tokens: int,
    agent_role: str,
) -> AgentOutput:
    fallback = fallback_document(task_input, user_payload)
    if fallback is not None:
        agent_metrics.record_node_execution(agent_role, "emit:fallback_deterministic")
        logger.warning(
            "formatter.llm_fallback_deterministic",
            task_id=str(input.task_id),
            max_tokens=max_tokens,
        )
        return AgentOutput(
            task_id=input.task_id,
            status="partial",
            confidence=fallback.meta.confidence,
            output=fallback,
            error_message=None,
        )
    # No deterministic source to render: this stays an honest hard failure.
    return invalid_output(input=input, task_input=task_input, agent_role=agent_role)


def fallback_document(
    task_input: FormatterInput,
    user_payload: dict[str, Any],
) -> ContentDocument | None:
    """Emergency deterministic emit when Formatter LLM truncates/fails.

    No LLM is left to treat an envelope as data, so the envelope is unwrapped and only
    its payload may be shown. A source that was nothing but an envelope yields ``None``:
    an honest hard failure beats printing tool text as the assistant's own answer
    (ADR 0025 / V3).

    The confidence is the measured worker number capped by ``REVIEW_CONFIDENCE_CAP``:
    a degraded emit is not a measurement, and the passthrough constant would report a
    confident answer for a broken turn (C10 / F5).
    """
    raw = str(user_payload.get("final_text") or task_input.worker_summary or "").strip()
    source = UntrustedEnvelopePolicy.unwrap(raw)
    if not source:
        if raw:
            logger.warning("formatter.fallback_envelope_only_source", task_id=str(task_input.task_id))
        return None
    confidence = _fallback_confidence(task_input)
    document, _mode = aligned_document_from_source(source, task_input=task_input, confidence=confidence)
    if document.meta.confidence == confidence:
        return document
    # ``align_formatter_meta`` lifts a sub-threshold number back to the pipeline floor,
    # because a *measured* answer must not look unsure. A degradation is not a
    # measurement: the cap is the ceiling here, so it is applied last (C10 / F5).
    return document.model_copy(update={"meta": document.meta.model_copy(update={"confidence": confidence})})


def _fallback_confidence(task_input: FormatterInput) -> float:
    """Confidence of an emergency emit: the measurement, capped by the review ceiling.

    ``FORMATTER_FAST_PATH_CONFIDENCE`` describes a sanctioned no-LLM passthrough, not a
    turn whose LLM call failed. With no ``WorkerResult`` nothing was measured, so the cap
    itself is the honest ceiling rather than a confident-looking constant.
    """
    if task_input.worker_result is None:
        return REVIEW_CONFIDENCE_CAP
    from palatium_ai.application.agents.formatter.grounded_render import measured_confidence

    return min(measured_confidence(task_input.worker_result), REVIEW_CONFIDENCE_CAP)


def empty_document(response_locale: str) -> ContentDocument:
    locale = ReplyLocalePolicy.normalize(response_locale) or "und"
    return ContentDocument(
        schema_version=1,
        locale=locale,
        title=None,
        blocks=(),
        actions=(),
        meta=DocumentMeta(
            confidence=0.0,
            requires_review=True,
            source_refs=(),
            interaction="none",
        ),
    )
