# src/palatium_ai/domain/policies/completion_budget.py

"""Which completion ceiling a Formatter call may use — pure axis resolution (I9/I18).

One closed-list axis (:data:`CompletionProfile`) selected from signals the turn already
carries: the requested body shape, the task kind, the composition style hint, and the
generation capability. The *numbers* are not here: they live in
``orchestration/policy.yaml`` (``completion_budget.profiles``), because a ceiling is a
measured product decision, not a code constant (055).

Why the axis exists at all: grounded JSON repeats every claim inside its citation, so a
document of the same length costs roughly twice the completion tokens of plain prose
(ADR-0015). A single global ceiling therefore either truncates long documents (the
2026-11-20 incident: ``unbalanced`` JSON at 1 536 tokens) or lets a one-line greeting
reserve the budget of a legal memo. Per-shape ceilings are the only way to keep both the
answer complete and ``latency_budget_ms`` meaningful.

Pure domain: no I/O, no policy file access. ``application/agents/formatter/budgets.py``
reads the table and passes the ceiling in.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from palatium_ai.domain.policies.types import (
    COMPLETION_PROFILE_DEFAULT,
    CompletionProfile,
    ResponseShape,
    TaskKind,
)

#: ``Buttonless`` kinds have no body of their own (a greeting, a stored identity fact, a
#: clarification question). Their answer is one short utterance, never a document.
_PROSE_KINDS: Final[frozenset[str]] = frozenset(
    {"social_conversation", "identity_question", "clarification_needed"},
)
#: Composition hints that mean "a short utterance" (``FormatterStyleHint`` members).
_PROSE_STYLES: Final[frozenset[str]] = frozenset({"social_reply", "clarify_open"})
#: Hints that mean "the user asked for a document to be written" — the longest output.
_DRAFT_STYLES: Final[frozenset[str]] = frozenset({"document_generation", "content_generation"})
#: Capability that asks for exact payload, not an analysis.
_EXTRACTION_CAPABILITY: Final[str] = "verbatim_extraction"


def resolve_completion_profile(
    *,
    shape: ResponseShape | str | None = None,
    task_kind: TaskKind | str | None = None,
    style_hint: str | None = None,
    capabilities: Sequence[str] = (),
) -> CompletionProfile:
    """Pick the budget profile for one Formatter call — deterministic, never guessy.

    Precedence is deliberate and documented in order; each earlier rule is a stronger
    statement about the output than the one below it:

    1. a bodyless kind is prose however the other axes look (a greeting with a stray
       ``document_analysis`` label is still one sentence);
    2. an explicit short-utterance style hint is prose;
    3. ``verbatim_extraction`` is extraction — the answer is a quote, not a document;
    4. a drafting style hint wins over the shape: a drafted order with a comparison
       table inside is still a drafted order and needs the long ceiling;
    5. the requested body shape picks analysis/comparison/prose;
    6. otherwise the default upper bound, which is never narrower than the largest
       shaped profile.
    """
    kind = (task_kind or "").strip()
    if kind in _PROSE_KINDS:
        return "prose"

    style = (style_hint or "").strip()
    if style in _PROSE_STYLES:
        return "prose"
    if _EXTRACTION_CAPABILITY in capabilities:
        return "extraction"
    if style in _DRAFT_STYLES:
        return "procedural_drafting"

    body = (shape or "").strip()
    match body:
        case "document_analysis":
            return "analysis"
        case "comparison_table":
            return "comparison"
        case "prose":
            return "prose"
        case _:
            return COMPLETION_PROFILE_DEFAULT


__all__ = ["resolve_completion_profile"]
