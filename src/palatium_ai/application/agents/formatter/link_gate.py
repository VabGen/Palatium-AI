# src/palatium_ai/application/agents/formatter/link_gate.py

"""Bridge between the link policy and the per-turn allowlist (V2/D1).

The policy is pure and the allowlist is a turn-scoped ContextVar; this module is the
one place that joins them and records the metric, so every preview funnel reports the
same way ("preview" surface) and the document boundary reports its own ("document"),
without a second copy of the wiring (050).

In ``observe`` mode the text is returned untouched but every occurrence is still
recorded with ``outcome="observed"``: that count is the measurement that decides when
prose enforcement can be switched on.
"""

from __future__ import annotations

from palatium_ai.application.services.turn_link_allowlist import (
    get_turn_link_allowlist,
    get_turn_link_prose_mode,
)
from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.content import ContentBlock
from palatium_ai.domain.policies.link_safety import LinkSafetyPolicy, StripEvent

logger = get_logger(__name__)


def sanitize_preview_text(text: str) -> str:
    """Strip images / gate links in one streamed text frame; count what left."""
    result = LinkSafetyPolicy.sanitize(
        text,
        get_turn_link_allowlist(),
        prose_mode=get_turn_link_prose_mode(),
    )
    _record(result.events)
    return result.text


def sanitize_preview_block(block: ContentBlock) -> ContentBlock | None:
    """Gate one streamed block; ``None`` when nothing but a URL was in it."""
    clean, events = LinkSafetyPolicy.sanitize_block(
        block,
        get_turn_link_allowlist(),
        prose_mode=get_turn_link_prose_mode(),
    )
    _record(events)
    return clean


def _record(events: tuple[StripEvent, ...]) -> None:
    for event in events:
        agent_metrics.record_urls_stripped(
            reason=event.reason,
            surface="preview",
            outcome=event.outcome,
        )
        if event.outcome == "observed":
            # No address, no prose: a count and a closed reason only (040, 045).
            logger.debug("link.allowlist.observed", surface="preview", reason=event.reason)


__all__ = ["sanitize_preview_block", "sanitize_preview_text"]
