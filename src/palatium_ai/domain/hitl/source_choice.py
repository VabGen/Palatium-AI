# src/palatium_ai/domain/hitl/source_choice.py

"""HITL card: which *world* answers when Continuity is medium-confident (ADR 0032 W4).

Closed options only — never LLM-invented labels. Distinct from ``filesel_*`` (pick a
local upload): this card asks СЭД / thread uploads / knowledge (SPEC-008).
"""

from __future__ import annotations

import re

from palatium_ai.domain.content import ActionSpec
from palatium_ai.domain.policies.answer_source import AnswerSourceDecision
from palatium_ai.domain.types.axes import AnswerSource

#: Server-owned namespace for answer-source picks (never free-form).
SOURCE_CHOICE_ACTION_PREFIX = "srcsel_"
SRCSEL_EDMS = f"{SOURCE_CHOICE_ACTION_PREFIX}edms"
SRCSEL_THREAD = f"{SOURCE_CHOICE_ACTION_PREFIX}thread"
SRCSEL_KNOWLEDGE = f"{SOURCE_CHOICE_ACTION_PREFIX}knowledge"

_ACTION_TO_SOURCE: dict[str, AnswerSource] = {
    SRCSEL_EDMS: "edms_corpus",
    SRCSEL_THREAD: "thread_attachments",
    SRCSEL_KNOWLEDGE: "knowledge_corpus",
}

_RESUME_ACTION_RE = re.compile(
    r"action_id=(srcsel_(?:edms|thread|knowledge))\b",
    re.IGNORECASE,
)

_HIGH = 0.95


class SourceChoiceCardPolicy:
    """Pure: competing answer worlds → closed source-choice actions."""

    @staticmethod
    def is_source_choice(action_id: str) -> bool:
        """True for an id this policy minted."""
        return (action_id or "").strip() in _ACTION_TO_SOURCE

    @classmethod
    def source_for_action_id(cls, action_id: str) -> AnswerSource | None:
        """Map ``srcsel_*`` → AnswerSource; None if unknown."""
        _ = cls
        return _ACTION_TO_SOURCE.get((action_id or "").strip())

    @classmethod
    def decision_from_resume_text(cls, text: str) -> AnswerSourceDecision | None:
        """Bind a filled HITL source pick from Continuity/Contextualizer rewrite."""
        match = _RESUME_ACTION_RE.search(text or "")
        if match is None:
            return None
        raw_id = match.group(1)
        source: AnswerSource | None = None
        for known, mapped in _ACTION_TO_SOURCE.items():
            if known.casefold() == raw_id.casefold():
                source = mapped
                break
        if source is None:
            return None
        return AnswerSourceDecision(
            source=source,
            reason="hitl_source_choice",
            confidence=_HIGH,
        )

    @classmethod
    def build_actions(
        cls,
        *,
        suggested: AnswerSource,
        has_thread_files: bool,
        edms_available: bool = True,
    ) -> tuple[ActionSpec, ...]:
        """Two-or-more closed worlds the user can pick; primary = Continuity suggestion."""
        _ = cls
        options: list[tuple[str, str, AnswerSource]] = []
        if edms_available:
            options.append((SRCSEL_EDMS, "В СЭД (Канцлер)", "edms_corpus"))
        if has_thread_files:
            options.append((SRCSEL_THREAD, "В прикреплённых файлах", "thread_attachments"))
        options.append((SRCSEL_KNOWLEDGE, "В базе знаний", "knowledge_corpus"))
        if len(options) < 2:
            return ()
        return tuple(
            ActionSpec(
                action_id=action_id,
                label=label,
                kind="custom",
                style="primary" if source == suggested else "secondary",
                selection_mode="single",
            )
            for action_id, label, source in options
        )

    @staticmethod
    def card_title(*, locale: str | None = None) -> str:
        """Short chrome — consequence-first (020)."""
        if (locale or "").lower().startswith("en"):
            return "Where should I look?"
        return "Где искать ответ?"

    @staticmethod
    def framing(*, locale: str | None = None) -> str:
        """Body above the buttons; no Select-files wording."""
        if (locale or "").lower().startswith("en"):
            return "I can search the EDMS corpus, your uploads in this chat, or the knowledge base. Pick one."
        return "Могу искать в СЭД, в файлах этого чата или в базе знаний. Выберите источник."
