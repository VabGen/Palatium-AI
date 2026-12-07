# src/palatium_ai/domain/policies/meta_answer.py

"""A phatic answer is an utterance — never a report about our own machinery (I20).

The defect this policy closes (live screenshot, 2026-11-20): the user typed «привет»
and got a headed report — «Ситуация», «РЕКОМЕНДАЦИИ», a callout with «Техническое
решение / Действие / Ожидание» — explaining that the user's name was present in
``user_facts`` but absent from ``<formatter_input>``. The model answered *about* the
payload instead of answering the user.

Why a deterministic check and not a prompt line: the Formatter prompt already forbids
meta talk (``_NO_META_RULE``) and the model ignored it. 020 is explicit — an
instruction is not a guardrail. This is the structural half of that rule, and it is the
same class as ``InternalVocabularyPolicy``: the answer is rejected on the way out even
when the model disobeys.

The check is *shape*, not wording (055): no phrase list, no keyword matching. A spoken
reply has no document chrome — no title, no headings, no callouts, no lists, no tables
— and stays short. Anything richer on a phatic turn is a report by construction: the
caller keeps the body under ``requires_review`` (drop title chrome) and **never**
swaps it for a canned greeting (ADR 0020 / alive 2026-12-01 — I20 is observable, not
a second writer).

Scope is deliberately one kind. ``identity_question`` and ``clarification_needed`` are
already deterministic rows in ``orchestration/policy.yaml`` (``memory_lookup`` / card),
so they cannot reach the composing model this guard exists for; gating them here would
only risk refusing an honest stored-fact answer.
"""

from __future__ import annotations

from typing import Final, Literal

from pydantic import BaseModel, Field

from palatium_ai.domain.content.content_document import ContentDocument

#: The one kind whose live answer is composed by a model from an empty ``final_text``.
_UTTERANCE_KINDS: Final[frozenset[str]] = frozenset({"social_conversation"})

#: Document chrome on a spoken turn means the model laid out an analysis. Closed
#: set of block types from the document contract (no block type is invented here).
_CHROME_BLOCK_TYPES: Final[frozenset[str]] = frozenset(
    {
        "heading",
        "callout",
        "table",
        "list",
        "steps",
        "kv",
        "chart",
        "code",
        "formula",
        "divider",
        "widget",
    }
)

#: «Здравствуйте! Чем помочь?» is two paragraphs; a third one is prose, not a greeting.
_MAX_PARAGRAPHS: Final = 2
#: A greeting stays a line; the drifted report in the screenshot was ~1.5k characters.
_MAX_CHARS: Final = 320


class MetaAnswerVerdict(BaseModel):
    """Deterministic outcome of one phatic-answer check (stable reasons for metrics)."""

    model_config = {"frozen": True}

    leaked: bool
    reason: str = Field(min_length=1, max_length=64)
    #: What the caller may do with a leak — the cheapest repair that still keeps the
    #: user's answer. ``drop_title`` is the *chrome* case: a spoken reply composed under
    #: the typed contract carries a document title the schema allows and the model adds
    #: by habit. The title is not the answer, so discarding the whole body is the live
    #: "streamed one answer, then swapped in a template" defect (2026-11-30). Every
    #: other leak (structure, length) means the body itself is a report → ``replace``.
    repair: Literal["none", "drop_title", "replace"] = "none"


class MetaAnswerPolicy:
    """Pure: is this answer a spoken reply, or a report about the turn's plumbing?"""

    @classmethod
    def evaluate(cls, *, task_kind: str | None, document: ContentDocument) -> MetaAnswerVerdict:
        """Return ``leaked`` when a phatic turn produced document structure.

        Never raises and never mutates: the caller decides what replaces the answer.
        """
        kind = (task_kind or "").strip()
        if kind not in _UTTERANCE_KINDS:
            return _verdict(reason="not_utterance_kind")
        if not document.blocks:
            # An empty body is already refused by the document contract (I1/I7);
            # reporting it as a meta leak here would name the wrong defect.
            return _verdict(reason="empty_document")
        # Structure and length decide *what the body is*; the title only decides whether
        # the chrome is cheap to remove. A report wearing a title must still be replaced
        # (I20), while a spoken line wearing one keeps its words (2026-11-30).
        chrome = next((block.type for block in document.blocks if block.type in _CHROME_BLOCK_TYPES), None)
        paragraphs = sum(1 for block in document.blocks if block.type == "paragraph")
        body_is_report = (
            chrome is not None or paragraphs > _MAX_PARAGRAPHS or len(document.plain_text(limit=_MAX_CHARS + 1)) > _MAX_CHARS
        )
        if (document.title or "").strip():
            # The title is the first chrome the user sees, so it keeps naming the reason;
            # the repair is what may differ.
            return _leaked("title_on_utterance", repair="replace" if body_is_report else "drop_title")
        if chrome is not None:
            return _leaked(f"structure_on_utterance:{chrome}")
        if paragraphs > _MAX_PARAGRAPHS:
            return _leaked("too_many_paragraphs")
        if len(document.plain_text(limit=_MAX_CHARS + 1)) > _MAX_CHARS:
            return _leaked("too_long_for_utterance")
        return _verdict(reason="utterance")


def _leaked(reason: str, *, repair: Literal["drop_title", "replace"] = "replace") -> MetaAnswerVerdict:
    return MetaAnswerVerdict(leaked=True, reason=reason, repair=repair)


def _verdict(*, reason: str) -> MetaAnswerVerdict:
    return MetaAnswerVerdict(leaked=False, reason=reason)


__all__ = ["MetaAnswerPolicy", "MetaAnswerVerdict"]
