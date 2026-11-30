# src/palatium_ai/domain/memory/clear_payload.py

"""Pending payload for HITL-gated memory clear (W11)."""

from __future__ import annotations

from pydantic import BaseModel, Field

#: How many thread buckets one approved Clear may erase before the list is treated as
#: truncated. One page keeps a single approval from becoming an unbounded scan; a user
#: above it is an ops signal (the clear reports ``threads_truncated``), never a silent
#: partial erase. Shared with the repository so the cap cannot drift between the query
#: that reads the ids and the code that interprets the result.
MAX_CLEAR_THREADS = 5000


class MemoryClearPayload(BaseModel, frozen=True):
    """Stashed until HITL approve; then Medium purge + clear_user_graph enqueue."""

    task_id: str = Field(min_length=1, max_length=128)
    thread_id: str = Field(min_length=1, max_length=128)
    user_id: str = Field(min_length=1, max_length=128)
    org_id: str = Field(default="", max_length=128)
