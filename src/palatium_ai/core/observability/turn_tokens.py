# src/palatium_ai/core/observability/turn_tokens.py

"""Per-turn model-call collector (ContextVar, complements hop_timings).

The unit is the *request*, not the answer: SPEC-004 §10 п.4 counts every chat request of
the turn — classifier, routing agents, worker, writer, retries, repair repeats and the
vision tier. Embedding requests are model calls too, but they get their own counter
(``embedding_calls``): a recall session that fires 115 embeds must be visible, while
merging them into ``llm_calls`` would make a document turn's budget unreadable.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field

from palatium_ai.core.logging import get_logger

logger = get_logger(__name__)


@dataclass(slots=True)
class AgentTokenUsage:
    """Tokens attributed to one agent LLM call."""

    agent: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float = 0.0


@dataclass
class TurnTokenCollector:
    """Mutable token totals for the active turn."""

    usages: list[AgentTokenUsage] = field(default_factory=list)
    #: Chat requests that were started but produced no usage sample — a failed attempt
    #: that will be retried, or a provider that answered without token counts. Without
    #: them ``llm_calls`` would silently count only *successful* calls, and the retry a
    #: budget is supposed to see would disappear (SPEC-004 §10 п.4, 050).
    attempts: int = 0
    #: Embedding requests of the turn (own counter, never part of ``llm_calls``).
    embedding_calls: int = 0

    def note_attempt(self) -> None:
        """Count one chat request that is about to leave the process."""
        self.attempts += 1

    def note_embedding_call(self) -> None:
        """Count one embedding request (batched texts are one request)."""
        self.embedding_calls += 1

    def record(
        self,
        *,
        agent: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float = 0.0,
    ) -> None:
        """Append one LLM usage sample for this turn."""
        if prompt_tokens <= 0 and completion_tokens <= 0:
            return
        self.usages.append(
            AgentTokenUsage(
                agent=agent,
                model=model,
                prompt_tokens=max(0, prompt_tokens),
                completion_tokens=max(0, completion_tokens),
                cost_usd=max(0.0, cost_usd),
            )
        )

    def as_log_fields(self) -> dict[str, object]:
        """Compact token summary for structlog."""
        prompt_total = sum(item.prompt_tokens for item in self.usages)
        completion_total = sum(item.completion_tokens for item in self.usages)
        cost_total = sum(item.cost_usd for item in self.usages)
        by_agent: dict[str, int] = {}
        for item in self.usages:
            by_agent[item.agent] = by_agent.get(item.agent, 0) + item.prompt_tokens + item.completion_tokens
        # ``llm_calls`` has one source only: the attempt hook on the request boundary.
        # A usage sample cannot exist without a request, so ``successful > attempts`` is a
        # meter bypass (some path calls the model without ``note_attempt``), not a normal
        # state — ``max()`` across two counters would hide exactly that defect (050).
        successful = len(self.usages)
        if successful > self.attempts:
            logger.error(
                "turn_tokens.meter_bypass",
                successful_calls=successful,
                attempts=self.attempts,
            )
        return {
            "token_prompt_total": prompt_total,
            "token_completion_total": completion_total,
            "token_total": prompt_total + completion_total,
            "token_by_agent": by_agent,
            # Every chat request the turn started, failed attempts included (§10 п.4).
            "llm_calls": self.attempts,
            # The pre-fix axis: calls that came back with a usage sample. Kept side by side
            # so the "before → after" table compares like with like after the guard lands.
            "llm_calls_successful": successful,
            "embedding_calls": self.embedding_calls,
            "cost_usd_total": round(cost_total, 6),
        }


_current: ContextVar[TurnTokenCollector | None] = ContextVar("turn_tokens", default=None)


def get_turn_token_collector() -> TurnTokenCollector | None:
    """Return collector for the active turn, if any."""
    return _current.get()


@contextmanager
def turn_token_usage() -> Iterator[TurnTokenCollector]:
    """Bind a fresh token collector for one IntentService turn."""
    collector = TurnTokenCollector()
    token: Token[TurnTokenCollector | None] = _current.set(collector)
    try:
        yield collector
    finally:
        _current.reset(token)
