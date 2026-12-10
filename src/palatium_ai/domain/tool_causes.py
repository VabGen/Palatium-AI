# src/palatium_ai/domain/tool_causes.py

"""Why a plan carries no tool call — a closed vocabulary, in a leaf module (ADR 0045).

The type lives here, and not in :mod:`palatium_ai.domain.policies.tool_capabilities`,
for one structural reason: ``domain.mcp.models`` needs it on a *model field*, so the
import happens at class-creation time. ``policies.tool_capabilities`` is a submodule of
the ``policies`` package, and importing any submodule runs ``policies/__init__``, which
imports every policy — including modules that import ``domain.mcp.models`` back. That is
a cycle (`mcp.models → policies.tool_capabilities → policies/__init__ → … → mcp.models`),
and `tests/unit/test_domain_import_cycle.py` fails on it.

A leaf module with no domain imports breaks the cycle without moving the vocabulary:
``policies.tool_capabilities`` re-exports the name, so every existing
``from …tool_capabilities import ReasonOnlyCause`` keeps working, and ``domain.mcp.models``
imports the leaf directly.

The meaning is unchanged: the cause is typed by the planner, so a new reason is a
contract change, not a phrase in a prompt.
"""

from __future__ import annotations

from typing import Literal

#: Reasons a plan may be ``reason_only`` (no tool call). The first five describe a turn
#: whose honest answer is «this source is unreachable from here» — the rest mean the turn
#: does not owe a tool call at all.
ReasonOnlyCause = Literal[
    #: The current context already answers the ask; retrieval would only add noise.
    "context_sufficient",
    #: The turn carries fenced upload text; the file *is* the evidence.
    "attachment_fence",
    #: Continuity trusts the dialog prior; re-retrieval is redundant.
    "trusted_prior",
    #: A composition ask: retrieval would pull the answer toward unrelated documents.
    "content_generation",
    #: Adaptive grounding is off for this turn; nothing is expected to be retrieved.
    "grounding_disabled",
    #: ``requires_mcp`` is set but no allowed tool reaches the source the user named.
    "no_matching_tool",
    #: The EDMS world was requested but no EDMS binding resolved (server/tool unavailable).
    "corpus_tool_unavailable",
]

__all__ = ["ReasonOnlyCause"]
