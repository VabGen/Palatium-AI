# src/palatium_ai/domain/policies/grounding.py

"""Adaptive grounding decisions (Retrieve-Check-Route, 055).

Pure policy: grounding mode + empty retrieval → degrade / clarify / stub.
Feature flag lives in ObservabilityConfig; callers pass ``enabled``.
"""

from __future__ import annotations

import re

from typing import Literal

from pydantic import BaseModel, Field

from palatium_ai.domain.policies.types import GROUNDING_DEFAULT, GroundingMode

GroundingEmptyAction = Literal["stub", "degrade_reason", "clarify"]


class GroundingEmptyDecision(BaseModel):
    """How Researcher should handle empty MCP retrieval."""

    model_config = {"frozen": True}

    action: GroundingEmptyAction
    reason: str = Field(min_length=1, max_length=128)


_CLARIFY_QUERY_MAX = 120
#: Machine chrome Continuity keeps in the effective ask for routing — never echo it.
_SELECTED_OPTION_RE = re.compile(r"\[selected_option\s+[^\]]*\]", re.IGNORECASE)


class GroundingPolicy:
    """Pure domain policy for adaptive grounding routing."""

    @classmethod
    def coerce_mode(cls, raw: object) -> GroundingMode:
        if isinstance(raw, str) and raw.strip() in {"required", "optional", "none"}:
            return raw.strip()  # type: ignore[return-value]
        return GROUNDING_DEFAULT

    @classmethod
    def allows_prior_grounded_skip(
        cls,
        *,
        enabled: bool,
        grounding: GroundingMode | str | None,
    ) -> bool:
        """Whether ExecutionPlanner may answer from trusted dialog prior without retrieval.

        ``grounding=required`` means this turn needs source evidence. Dialog prior
        (or sticky OCR from an earlier upload) must not short-circuit into
        ``reason_only`` — that path skipped MCP and echoed the wrong file (055).
        Explicit turn fences still use ``has_attachment_context`` separately.
        """
        if not enabled:
            return True
        return cls.coerce_mode(grounding) != "required"

    @classmethod
    def decide_empty_retrieval(
        cls,
        *,
        enabled: bool,
        grounding: GroundingMode | str | None,
        task_kind: str | None = None,
    ) -> GroundingEmptyDecision:
        """Empty search_knowledge outcome when Adaptive Grounding is on/off."""
        if not enabled:
            return GroundingEmptyDecision(action="stub", reason="adaptive_grounding_off")
        mode = cls.coerce_mode(grounding)
        # ``grounding=optional`` is an explicit licence to answer a knowledge ask from
        # the model's own knowledge when retrieval is empty (adaptive grounding). The
        # turn is marked ``grounding_degraded`` downstream, so an honest answer is not
        # "small talk"; interrogating the user instead would make the optional axis
        # meaningless and contradict the no-clarify rule for optional asks.
        # ``task_kind`` stays part of the signature for callers that pass it; the mode
        # alone decides. Only ``required`` may force a clarification (I2).
        if mode == "required":
            return GroundingEmptyDecision(action="clarify", reason="grounding_required_empty")
        if mode == "none":
            # Planner should not have retrieved; if it did, still answer from knowledge.
            return GroundingEmptyDecision(action="degrade_reason", reason="grounding_none_empty")
        return GroundingEmptyDecision(action="degrade_reason", reason="grounding_optional_empty")

    @classmethod
    def display_query(cls, user_text: str | None) -> str:
        """User-visible ask for clarify copy — strip HITL machine chrome (I4 / I7).

        Continuity may keep ``[selected_option action_id=…]`` in the effective ask for
        routing; echoing that chrome into grounding refusals looks like a stack dump
        and confuses the next turn (alive 2026-12-03).
        """
        raw = " ".join((user_text or "").split())
        if not raw:
            return ""
        cleaned = _SELECTED_OPTION_RE.sub(" ", raw)
        return " ".join(cleaned.split())

    @classmethod
    def required_empty_clarification(cls, user_text: str | None) -> str:
        """Query-aware clarification when required grounding has no retrieval hits."""
        snippet = cls.display_query(user_text)
        if len(snippet) > _CLARIFY_QUERY_MAX:
            snippet = f"{snippet[: _CLARIFY_QUERY_MAX - 1]}…"
        if snippet:
            return (
                f"По запросу «{snippet}» нет данных в доступных источниках. "
                "Для ответа нужны ваши данные — уточните источник "
                "(файл, документ, период) или приложите файл."
            )
        return (
            "Нет данных: для ответа нужны ваши данные (файл, документ или запись), "
            "которых сейчас нет. Уточните источник или приложите файл."
        )

    @classmethod
    def empty_corpus_clarification(cls, user_text: str | None) -> str:
        """Clarification when the scope holds *no documents at all*.

        The actionable fact is "nothing is loaded here yet", not "nothing matched your
        words". The prose deliberately names no scope identifiers, counts, tool names or
        payload fields (user id, thread, project, ``corpus_documents``): knowledge that a
        search *ran* is not evidence about the user (I7), and a count would describe the
        size of their corpus in an answer body.
        """
        snippet = cls.display_query(user_text)
        if len(snippet) > _CLARIFY_QUERY_MAX:
            snippet = f"{snippet[: _CLARIFY_QUERY_MAX - 1]}…"
        if snippet:
            return (
                f"По запросу «{snippet}» в базе знаний пока нет ни одного документа. "
                "Загрузите документ или укажите другой источник — тогда я смогу ответить по нему."
            )
        return (
            "В базе знаний пока нет ни одного документа. "
            "Загрузите документ или укажите другой источник — тогда я смогу ответить по нему."
        )
