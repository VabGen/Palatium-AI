# src/palatium_ai\application\agents\llm_concurrency.py

"""Process-wide LLM call semaphore (Harness chokepoint, ADR-0011 / SPEC-007 budgets).

The ceiling lives on ``TurnBudgets.max_concurrent_llm_calls`` (``policy.yaml``) — the same
config family as ``enforcement``, not a new env key. Subagent fan-out stays on
``ORCHESTRATION_MAX_PARALLEL_SUBAGENTS``.
"""

from __future__ import annotations

import asyncio

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from palatium_ai.application.orchestration.policy import shipped_policy
from palatium_ai.core.observability.metrics import agent_metrics

_semaphore: asyncio.Semaphore | None = None
_limit: int | None = None
_in_flight: int = 0
_waiting: int = 0


def _publish() -> None:
    limit = _limit if _limit is not None else 0
    agent_metrics.set_llm_call_inflight(in_flight=_in_flight, waiting=_waiting, limit=limit)


def _ensure_semaphore() -> asyncio.Semaphore:
    """Lazy-init once from shipped policy; tests rebuild via ``reset_llm_concurrency_for_tests``.

    Do not re-sync to policy on every acquire: a test ceiling (``limit=2``) would otherwise
    be overwritten by ``max_concurrent_llm_calls`` on the next call.
    """
    global _semaphore, _limit
    if _semaphore is None:
        configured = int(shipped_policy().budgets.max_concurrent_llm_calls)
        _semaphore = asyncio.Semaphore(configured)
        _limit = configured
        _publish()
    return _semaphore


def reset_llm_concurrency_for_tests(*, limit: int | None = None) -> None:
    """Drop the process semaphore so the next acquire rebuilds from policy (or ``limit``)."""
    global _semaphore, _limit, _in_flight, _waiting
    _in_flight = 0
    _waiting = 0
    if limit is None:
        _semaphore = None
        _limit = None
        _publish()
        return
    _semaphore = asyncio.Semaphore(limit)
    _limit = limit
    _publish()


@asynccontextmanager
async def acquire_llm_slot() -> AsyncIterator[None]:
    """Wait for a free LLM slot; update in-flight / waiting gauges around the call."""
    global _in_flight, _waiting
    sem = _ensure_semaphore()
    _waiting += 1
    _publish()
    try:
        await sem.acquire()
    finally:
        _waiting = max(0, _waiting - 1)
    _in_flight += 1
    _publish()
    try:
        yield
    finally:
        _in_flight = max(0, _in_flight - 1)
        sem.release()
        _publish()


__all__ = ["acquire_llm_slot", "reset_llm_concurrency_for_tests"]
