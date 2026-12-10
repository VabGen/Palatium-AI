# src/palatium_ai/application/agents/formatter/expand_surface.py

"""Last-surface ExpandAnswerPolicy gate: inventing after the researcher must not ship.

Alive defect (2026-12-02): analysis / compare / «полная инфа» turns were tagged
``transformation=expand`` (or capability ``expand``). The surface gate then replaced an
already-streamed passport/risks answer with «Углубление недоступно» + numbered quotes —
a stream→final repaint forbidden by 040. The gate must only fire on Continuity expand
of a prior answer, and must never rewrite after typed blocks are already on screen.

Alive defect (2026-12-02, wall of text): stuffing the whole extractive string into one
``ParagraphBlock`` made the UI collapse newlines into an unreadable dump. Lead + list.
"""

from __future__ import annotations

import re

from palatium_ai.application.agents.researcher.expand_repair import file_body_from_fence
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.content import (
    ContentDocument,
    DocumentMeta,
    ListBlock,
    ListItem,
    ParagraphBlock,
)
from palatium_ai.domain.policies.expand_answer import ExpandAnswerPolicy
from palatium_ai.domain.policies.internal_vocabulary import InternalVocabularyPolicy
from palatium_ai.domain.policies.locale import ReplyLocalePolicy

logger = get_logger(__name__)

_ITEM_PREFIX_RE = re.compile(r"^(?:\[\d+\]|\d+\.|-)\s+")


def _is_continuity_expand(task_input: FormatterInput) -> bool:
    """True only for transform-prior expand of a prior answer (alive SPEC-008 S5).

    Axes, not shapes: a sticky ``document_analysis`` follow-up («а подробнее») is
    still Continuity expand when ``refers_to_prior`` and ``prior_context`` hold.
    First-pass mis-tags keep ``refers_to_prior=False`` and stay skipped.
    """
    if task_input.transformation.strip() != "expand":
        return False
    if not (task_input.prior_context or "").strip():
        return False
    return bool(task_input.refers_to_prior)


def _structured_blocks_already_painted() -> bool:
    """True when at least one typed ``block_delta`` already reached the client."""
    from palatium_ai.application.services.turn_sse_bridge import get_turn_sse_bridge

    bridge = get_turn_sse_bridge()
    return bridge is not None and bool(getattr(bridge, "structured_incremental_started", False))


#: Split a wall where ``[n]`` / ``n.`` / ``-`` markers lost their newlines inside one ``<p>``.
_JAMMED_ITEM_RE = re.compile(r"(?=(?:\[\d+\]|\d+\.|-)\s)")


def _extractive_lines(text: str) -> list[str]:
    raw = (text or "").strip()
    if not raw:
        return []
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if len(lines) >= 2:
        return lines
    # Single visual line (HTML collapsed newlines) — recover items by marker.
    parts = [part.strip() for part in _JAMMED_ITEM_RE.split(lines[0] if lines else raw) if part.strip()]
    return parts or lines or [raw]


def document_from_extractive_answer(
    text: str,
    *,
    locale: str | None,
    source_refs: tuple[str, ...] = (),
    confidence: float = 0.55,
) -> ContentDocument:
    """Render extractive/degraded expand as lead paragraph + list (readable UI)."""
    lines = _extractive_lines(text)
    lead = lines[0] if lines else (text or "").strip() or "—"
    items: list[ListItem] = []
    trail: list[str] = []
    for line in lines[1:]:
        if _ITEM_PREFIX_RE.match(line):
            items.append(ListItem(text=_ITEM_PREFIX_RE.sub("", line).strip() or line))
        else:
            trail.append(line)
    blocks: list[ParagraphBlock | ListBlock] = [ParagraphBlock(type="paragraph", text=lead)]
    if items:
        blocks.append(ListBlock(type="list", style="unordered", items=tuple(items)))
    if trail:
        blocks.extend(ParagraphBlock(type="paragraph", text=note) for note in trail)
    return ContentDocument(
        schema_version=1,
        locale=locale or "und",
        title="",
        blocks=tuple(blocks),
        actions=(),
        meta=DocumentMeta(
            confidence=confidence,
            requires_review=False,
            interaction="none",
            source_refs=source_refs,
        ),
    )


def _maybe_reshape_extractive_wall(document: ContentDocument, *, locale: str | None) -> ContentDocument:
    """If the answer is still one jammed extractive paragraph, open it into a list."""
    if len(document.blocks) != 1 or not isinstance(document.blocks[0], ParagraphBlock):
        return document
    text = document.blocks[0].text.strip()
    if not any(lead in text for lead in ExpandAnswerPolicy.extractive_lead_prefixes()):
        return document
    if not (_ITEM_PREFIX_RE.search(text) or _JAMMED_ITEM_RE.search(text)):
        return document
    reshaped = document_from_extractive_answer(
        text,
        locale=document.locale or locale or "und",
        source_refs=document.meta.source_refs,
        confidence=float(document.meta.confidence or 0.55),
    )
    return reshaped if len(reshaped.blocks) > 1 else document


def enforce_expand_surface(document: ContentDocument, task_input: FormatterInput) -> ContentDocument:
    """Replace a failing Continuity-expand answer with quote-only degraded text (no LLM).

    Skips: non-expand turns, first-pass (``refers_to_prior=False``), empty prior, and
    any turn that already painted ``block_delta`` (040 — no stream→final swap).
    """
    if not _is_continuity_expand(task_input):
        return document
    fence = file_body_from_fence(task_input.context_packet.untrusted_context)
    if not fence:
        return document
    plain = document.plain_text().strip()
    if any(marker in plain for marker in ExpandAnswerPolicy.degraded_markers()):
        return document
    locale = ReplyLocalePolicy.normalize(task_input.response_locale) or None
    ask = (task_input.raw_user_text or task_input.context_packet.user_text or "").strip()
    verdict = ExpandAnswerPolicy.inspect(
        prior_answer=task_input.prior_context or "",
        expand_answer=plain,
        file_body=fence,
        locale=locale,
        ask=ask,
    )
    if verdict.ok:
        return _maybe_reshape_extractive_wall(document, locale=locale)
    if _structured_blocks_already_painted():
        # Worker/formatter already streamed a user-visible body — replacing it with
        # degraded quotes is the «after streaming → Углубление недоступно» defect.
        logger.info(
            "formatter.expand_surface_skip_painted",
            violation_count=len(verdict.violations),
            violations=list(verdict.violations),
        )
        return document
    degraded = ExpandAnswerPolicy.degraded_answer(fence, locale=locale, ask=ask)
    logger.info(
        "formatter.expand_surface_degraded",
        violation_count=len(verdict.violations),
        violations=list(verdict.violations),
    )
    # Living extractive (focused ask / clause-N) has no banner — keep ≥0.7 so the
    # surface does not re-introduce quality_review via low meta.confidence.
    has_banner = any(marker in degraded for marker in ExpandAnswerPolicy.degraded_markers())
    if has_banner:
        agent_metrics.record_expand_outcome("degraded")
        confidence = min(float(document.meta.confidence or 0.0), 0.55)
    else:
        agent_metrics.record_expand_outcome("extractive")
        confidence = max(float(document.meta.confidence or 0.0), 0.7)
    # The gate builds this document *after* ``align_formatter_meta`` ran, so this is the
    # only user-facing body that would otherwise skip the internal-vocabulary boundary:
    # page addresses (``[[page 1]]``) from the file fence leaked as bullet text (L18/L25).
    return InternalVocabularyPolicy.sanitize_document(
        document_from_extractive_answer(
            degraded,
            locale=document.locale or locale or "und",
            source_refs=document.meta.source_refs,
            confidence=confidence,
        )
    )


__all__ = ["document_from_extractive_answer", "enforce_expand_surface"]
