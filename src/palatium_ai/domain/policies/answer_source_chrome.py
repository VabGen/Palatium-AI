# src/palatium_ai/domain/policies/answer_source_chrome.py

"""Composer chrome for Continuity ``answer_source`` (ADR 0032 — status, not a router).

Maps the closed AnswerSource world onto a small chrome kind the UI can paint as
read-only status (Знания / СЭД / вложения). Never invents a world from phrases.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, cast, get_args

from palatium_ai.domain.types.axes import ANSWER_SOURCES, AnswerSource

AnswerSourceChromeKind = Literal[
    "none",
    "knowledge",
    "edms",
    "attachments",
    "memory",
    "dialog",
    "clarify_source",
]

ANSWER_SOURCE_CHROME_KINDS: tuple[AnswerSourceChromeKind, ...] = cast(
    "tuple[AnswerSourceChromeKind, ...]",
    get_args(AnswerSourceChromeKind),
)

_SOURCE_TO_CHROME: dict[AnswerSource, AnswerSourceChromeKind] = {
    "none": "none",
    "knowledge_corpus": "knowledge",
    "edms_corpus": "edms",
    "thread_attachments": "attachments",
    "memory_facts": "memory",
    "dialog_transcript": "dialog",
}


def _coerce_answer_source(raw: str) -> AnswerSource:
    for source in ANSWER_SOURCES:
        if raw == source:
            return source
    return "none"


@dataclass(frozen=True, slots=True)
class AnswerSourceChrome:
    """Read-only composer status for the resolved answer world."""

    kind: AnswerSourceChromeKind
    answer_source: AnswerSource
    #: Plural thread-file compare — Continuity ``attachment_scope=all`` (status only).
    multi_file_compare: bool = False
    clarify: bool = False


class AnswerSourceChromePolicy:
    """Pure map Continuity axes → composer chrome (no I/O)."""

    @staticmethod
    def closed_kinds() -> frozenset[AnswerSourceChromeKind]:
        return frozenset(ANSWER_SOURCE_CHROME_KINDS)

    @classmethod
    def resolve(
        cls,
        *,
        answer_source: str,
        clarify_answer_source: bool = False,
        attachment_scope: str = "auto",
    ) -> AnswerSourceChrome:
        source = _coerce_answer_source(answer_source)
        multi = (attachment_scope or "").strip() == "all" and source == "thread_attachments"
        if clarify_answer_source:
            return AnswerSourceChrome(
                kind="clarify_source",
                answer_source=source,
                multi_file_compare=False,
                clarify=True,
            )
        return AnswerSourceChrome(
            kind=_SOURCE_TO_CHROME.get(source, "none"),
            answer_source=source,
            multi_file_compare=multi,
            clarify=False,
        )

    @staticmethod
    def plan_honors_multi(
        *,
        multi_file_compare: bool,
        attachment_scope: str,
        tool_name: str | None,
    ) -> bool:
        """True when chrome multi_file matches an enforceable plural storage plan.

        Status-only chrome must not diverge from Continuity ``attachment_scope=all``
        + ``platform.read_attachment`` (P2 living). Mismatch is telemetry, not a
        silent rewrite of the plan.
        """
        if not multi_file_compare:
            return True
        return (attachment_scope or "").strip() == "all" and (tool_name or "").strip() == "read_attachment"
