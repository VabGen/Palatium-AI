# src/palatium_ai/domain/policies/tool_capabilities.py

"""What a tool-capable worker can actually reach — a fact, never a prompt guess (055).

The defect this module closes. A turn whose plan is ``reason_only`` (no tool call) reached
the writer with one sentence about «tool results that were not executed are unavailable —
say so». Nothing told the model *what was* reachable or *why* no tool ran, so the model
filled the gap with an invented cause («security policy», «clean slate»). A better
sentence would not fix that: an ungrounded sentence is the defect, not its wording.

Two facts replace it. The **cause** is typed by the planner (:data:`ReasonOnlyCause`) — a
closed ``Literal``, so a new reason is a contract change, not a phrase. The **reachable
groups** are derived from the role's own allow-list intersected with the pinned registry
(:func:`capability_groups_for`), so the answer can name EDMS, memory, skills or thread
attachments only when this role really has them.

Grouping is classification of tools we ship, not a scenario switch: one closed table maps
an ACL key to the capability a person understands. A tool that is not classified is
**not advertised** (fail closed) instead of being described by its technical name, which
is why ``mcp:platform.code_execute`` is listed even though the Researcher may not call it —
the role's allow-list decides visibility, not this table.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal, get_args

from palatium_ai.domain.tool_causes import ReasonOnlyCause as ReasonOnlyCause

#: User-facing capability families, in the order an answer should list them.
#: Closed (010): a new family is a contract change, not a word in a prompt.
CapabilityGroup = Literal[
    "edms",
    "knowledge",
    "memory",
    "attachments",
    "graph",
    "skills",
    "web",
    "analytics",
    "code",
]

CAPABILITY_GROUPS: tuple[CapabilityGroup, ...] = get_args(CapabilityGroup)

#: Which family answers a *declared* world (``AnswerSource``, ADR 0032). This is a match
#: against the turn's own axis, not a preference list: «the suggested action» means «the
#: source this turn said it needs», and nothing else. A world absent here has no match.
_GROUP_BY_ANSWER_SOURCE: dict[str, CapabilityGroup] = {
    "edms_corpus": "edms",
    "knowledge_corpus": "knowledge",
    "thread_attachments": "attachments",
    "memory_facts": "memory",
}

#: Second match, only when the turn declared no world: the task kind the planner itself
#: routes to a source (``_KNOWLEDGE_KINDS`` in ``execution_planner`` → ``search_knowledge``).
_GROUP_BY_TASK_KIND: dict[str, CapabilityGroup] = {
    "knowledge_request": "knowledge",
    "tool_execution": "knowledge",
}

#: Whole-server capabilities: every pinned tool of that server belongs to one family.
_GROUP_BY_SERVER: dict[str, CapabilityGroup] = {
    "edms": "edms",
    "analytics": "analytics",
}

#: Host-local ``platform`` tools, classified one by one. Every key of
#: ``tool_policy._PLATFORM_INPUT_SCHEMAS`` must appear here (pinned by
#: ``tests/unit/test_capability_limits_answer.py``), otherwise it silently disappears
#: from the advertised list.
_GROUP_BY_PLATFORM_TOOL: dict[str, CapabilityGroup] = {
    "ingest_document": "knowledge",
    "search_knowledge": "knowledge",
    "search_memory": "memory",
    "save_memory": "memory",
    "forget_memory": "memory",
    "extract_transcript_memories": "memory",
    "explain_belief": "memory",
    "memory_audit": "memory",
    "memory_verify": "memory",
    "graph_query": "graph",
    "skill_reference": "skills",
    "skill_search": "skills",
    "skill_manage": "skills",
    "web_fallback": "web",
    "read_attachment": "attachments",
    "code_execute": "code",
}

#: Typed cause of a ``reason_only`` plan (ADR 0045 § planner). The planner records it, the
#: writer relays it; no component invents a reason. ``no_matching_tool`` is the only value
#: whose honest answer is «this source is unreachable from here» — the rest mean the turn
#: does not owe a tool call at all.
#:
#: Re-exported from its leaf module: ``domain.mcp.models`` puts this type on a field, so it
#: must be importable without running ``policies/__init__`` (that import closed a cycle
#: through ``parallel_workers`` → ``mcp.models``; ``tests/unit/test_domain_import_cycle.py``
#: pins it). Existing ``from …tool_capabilities import ReasonOnlyCause`` keeps working.
#: (Imported at the top of the module; re-exported here so the name stays public.)


#: User-facing name of each family. Kept next to the closed enum so a family cannot be
#: advertised in the prompt without a name a person understands; the writer translates
#: into the thread language, the pair here is the fact it translates from.
CAPABILITY_GROUP_LABELS: dict[CapabilityGroup, str] = {
    "edms": "EDMS / СЭД (documents, employees, tasks)",
    "knowledge": "knowledge base (ingested documents)",
    "memory": "memory (what is known about this user)",
    "attachments": "files attached to this thread",
    "graph": "knowledge graph facts",
    "skills": "procedural skills",
    "web": "web search",
    "analytics": "analytics metrics",
    "code": "sandboxed code execution",
}


def _split_acl_key(acl_key: str) -> tuple[str, str] | None:
    """``mcp:<server>.<tool>`` -> ``(server, tool)``; ``None`` for anything else.

    Non-MCP allow-list entries (``skill:<name>``) are not tools the answer may advertise:
    a skill is procedural guidance loaded as text, not a data source.
    """
    raw = acl_key.strip()
    if not raw.startswith("mcp:"):
        return None
    server, _, tool = raw[len("mcp:") :].partition(".")
    if not server or not tool:
        return None
    return server, tool


def capability_group_for(acl_key: str) -> CapabilityGroup | None:
    """The user-facing family of one allow-list entry, or ``None`` when unclassified."""
    parts = _split_acl_key(acl_key)
    if parts is None:
        return None
    server, tool = parts
    if server == "platform":
        return _GROUP_BY_PLATFORM_TOOL.get(tool)
    return _GROUP_BY_SERVER.get(server)


def capability_groups_for(allowed_tools: Iterable[str]) -> tuple[CapabilityGroup, ...]:
    """Families this role can really reach, in the canonical order.

    ``allowed_tools`` is ``AgentConfig.allowed_tools`` (the ACL the executor enforces), so
    the list cannot promise a capability the role is not authorized to use.
    """
    reachable = {capability_group_for(key) for key in allowed_tools}
    return tuple(group for group in CAPABILITY_GROUPS if group in reachable)


def reachable_capability_groups(
    allowed_tools: Iterable[str],
    *,
    registered: Iterable[str] | None = None,
) -> tuple[CapabilityGroup, ...]:
    """Families this role can reach *and* the platform actually pinned.

    Two sources must agree before a capability is advertised: the role's ACL
    (``AgentConfig.allowed_tools``) and the pinned registry (``PlatformToolPin`` keys).
    An ACL entry without a pin runs nowhere, so promising it to the user would be the
    same fabrication the module exists to remove. ``registered`` is injectable for tests.
    """
    # Local import: ``tool_policy`` pulls the schema modules, and ``mcp.models`` imports
    # this module for ``ReasonOnlyCause`` — a top-level import would close the cycle.
    from palatium_ai.domain.mcp.tool_policy import iter_platform_pins

    registry = frozenset(registered) if registered is not None else frozenset(key for key, _ in iter_platform_pins())
    return capability_groups_for(key for key in allowed_tools if key in registry)


def suggested_capability_group(
    *,
    answer_source: str | None,
    task_kind: str | None,
    reachable: Iterable[CapabilityGroup],
) -> CapabilityGroup | None:
    """The family that matches this turn's own axes — ``None`` when nothing matches.

    Two facts are consulted, in this order: the world the turn declared
    (``answer_source``) and, only when it declared none, the task kind the planner routes
    to a source. A match is returned only when the role can reach it. Deliberately **no
    fallback order**: a declared world the role cannot reach is not swapped for a
    reachable one (that would recommend a different source than the ask named), and when
    nothing matches the honest answer lists what is reachable and lets the person pick.
    A fixed «always EDMS first» rule would recommend a document search for a SQL question.
    """
    available = frozenset(reachable)
    source = (answer_source or "").strip()
    # ``"none"`` is the wire default for «no world declared» (``ANSWER_SOURCE_DEFAULT``),
    # not a world that can be matched — the planner's kind may still speak for this turn.
    if source and source != "none":
        mapped = _GROUP_BY_ANSWER_SOURCE.get(source)
        return mapped if mapped in available else None
    mapped_kind = _GROUP_BY_TASK_KIND.get((task_kind or "").strip())
    return mapped_kind if mapped_kind in available else None


class CapabilityLimitsPolicy:
    """One decision about an unreachable source, so the answer is not model prose (I2/I7)."""

    @staticmethod
    def answers_for_unreachable_source(cause: ReasonOnlyCause | None) -> bool:
        """True only for the typed cause that means «no allowed tool reaches this data».

        Deliberately narrow: every other ``reason_only`` cause is a *positive* decision
        (context is enough, a fence is present, prior is trusted), and answering those with
        a capability statement would turn a normal turn into a refusal.
        """
        return cause == "no_matching_tool"


__all__ = [
    "CAPABILITY_GROUPS",
    "CAPABILITY_GROUP_LABELS",
    "CapabilityGroup",
    "CapabilityLimitsPolicy",
    "ReasonOnlyCause",
    "capability_group_for",
    "capability_groups_for",
    "reachable_capability_groups",
    "suggested_capability_group",
]
