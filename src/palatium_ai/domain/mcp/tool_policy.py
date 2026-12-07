# src/palatium_ai/domain/mcp/tool_policy.py

"""MCP tool ACL patterns and side-effect / HITL-before policy (Zero Trust).

Host control plane (Phase 5) — these gates stay on the platform Host, never on
the MCP server:
- ``PlatformToolPin`` + schema fingerprint
- HITL / ``requires_interrupt_before_call``
- Agent ACL (``is_tool_invocation_allowed``)
- paired with ``argument_policy``, ``MemoryNamespacePolicy``, ``wrap_untrusted``

Server ``annotations`` / self-attested readOnly are untrusted input only.

Platform registration contract (every MCP tool used in production):
1. Add frozen I/O in ``external_schemas`` / ``platform_schemas`` (SoT).
2. Add a ``PlatformToolPin`` here with side_effect, schema fingerprint,
   risk_tier, and requires_hitl (explicit; never trust server attestation).
3. Add ``mcp:<server>.<tool>`` to Researcher ``allowed_tools``.
4. Remote domains (edms/analytics): wire URL in ``MCP_SERVERS``.
   Host-local ``platform``: handler branch in bootstrap (no URL).

Unpinned or schema-mismatched tools classify as ``unknown`` → HITL interrupt;
``MCPRegistry.call_tool`` refuses them unless ``allow_unpinned=True`` (post-HITL).
"""

from __future__ import annotations

import hashlib
import json
import secrets

from typing import Literal

from pydantic import BaseModel, Field

from palatium_ai.domain.mcp.external_schemas import (
    ANALYTICS_SALES_METRICS_SCHEMA,
    EDMS_ARCHIVE_DOCUMENT_SCHEMA,
    EDMS_ATTACH_DOCUMENT_FILE_SCHEMA,
    EDMS_BPMN_START_AFTER_SCHEMA,
    EDMS_BPMN_START_BEFORE_SCHEMA,
    EDMS_CREATE_CORRESPONDENT_SCHEMA,
    EDMS_CREATE_DOCUMENT_SCHEMA,
    EDMS_DOWNLOAD_DOCUMENT_ATTACHMENT_SCHEMA,
    EDMS_FREE_REGISTER_DOCUMENT_SCHEMA,
    EDMS_GET_CURRENT_USER_SCHEMA,
    EDMS_GET_DIRECTORY_ITEM_SCHEMA,
    EDMS_GET_DOCUMENT_PROCESS_SUMMARY_SCHEMA,
    EDMS_GET_DOCUMENT_SCHEMA,
    EDMS_GET_EMPLOYEE_SCHEMA,
    EDMS_GET_MY_QUEUE_COUNTS_SCHEMA,
    EDMS_GET_MY_WORK_STATS_SCHEMA,
    EDMS_GET_SAVED_SEARCH_FILTER_SCHEMA,
    EDMS_GET_TASK_SCHEMA,
    EDMS_LIST_CUSTOM_VIEWS_SCHEMA,
    EDMS_LIST_DEPARTMENT_EMPLOYEES_SCHEMA,
    EDMS_LIST_DIRECTORIES_SCHEMA,
    EDMS_LIST_DOCUMENT_ADDITIONAL_DOCUMENTS_SCHEMA,
    EDMS_LIST_DOCUMENT_ATTACHMENTS_SCHEMA,
    EDMS_LIST_DOCUMENT_COMMENTS_SCHEMA,
    EDMS_LIST_DOCUMENT_FACETS_SCHEMA,
    EDMS_LIST_DOCUMENT_INTRODUCTIONS_SCHEMA,
    EDMS_LIST_DOCUMENT_RECIPIENTS_SCHEMA,
    EDMS_LIST_DOCUMENT_TASKS_SCHEMA,
    EDMS_LIST_RECENT_DOCUMENTS_SCHEMA,
    EDMS_LIST_RELATED_DOCUMENTS_SCHEMA,
    EDMS_LIST_SAVED_SEARCH_FILTERS_SCHEMA,
    EDMS_REGISTER_DOCUMENT_SCHEMA,
    EDMS_SEARCH_DIRECTORY_SCHEMA,
    EDMS_SEARCH_DOCUMENTS_SCHEMA,
    EDMS_SEARCH_EMPLOYEES_SCHEMA,
    EDMS_SEARCH_TASKS_SCHEMA,
)
from palatium_ai.domain.mcp.models import MCPToolDescriptor
from palatium_ai.domain.mcp.platform_schemas import (
    PLATFORM_CODE_EXECUTE_SCHEMA,
    PLATFORM_EXPLAIN_BELIEF_SCHEMA,
    PLATFORM_EXTRACT_TRANSCRIPT_MEMORIES_SCHEMA,
    PLATFORM_FORGET_MEMORY_SCHEMA,
    PLATFORM_GRAPH_QUERY_SCHEMA,
    PLATFORM_INGEST_DOCUMENT_SCHEMA,
    PLATFORM_MEMORY_AUDIT_SCHEMA,
    PLATFORM_MEMORY_VERIFY_SCHEMA,
    PLATFORM_READ_ATTACHMENT_SCHEMA,
    PLATFORM_SAVE_MEMORY_SCHEMA,
    PLATFORM_SEARCH_KNOWLEDGE_SCHEMA,
    PLATFORM_SEARCH_MEMORY_SCHEMA,
    PLATFORM_SKILL_MANAGE_SCHEMA,
    PLATFORM_SKILL_REFERENCE_SCHEMA,
    PLATFORM_SKILL_SEARCH_SCHEMA,
    PLATFORM_WEB_FALLBACK_SCHEMA,
)

SideEffectClass = Literal["read", "write", "unknown"]
ToolRiskTier = Literal["low", "medium", "high"]


def schema_fingerprint(schema: dict[str, object]) -> str:
    """Stable SHA-256 over canonical JSON Schema object."""
    canonical = json.dumps(schema, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class PlatformToolPin(BaseModel):
    """Platform-owned registration pin: side-effect + risk + HITL bound to schema."""

    model_config = {"frozen": True}

    side_effect: SideEffectClass
    schema_fingerprint: str = Field(min_length=64, max_length=64)
    risk_tier: ToolRiskTier
    requires_hitl: bool
    irreversible: bool = False


# Platform-pinned tools. MCP server self-attestation is never trusted
# to lower risk. Pin applies only when discovered inputSchema fingerprint matches.
_PLATFORM_SIDE_EFFECTS: dict[str, PlatformToolPin] = {
    "mcp:edms.get_current_user": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_GET_CURRENT_USER_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.search_documents": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_SEARCH_DOCUMENTS_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.get_document": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_GET_DOCUMENT_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.search_employees": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_SEARCH_EMPLOYEES_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.get_employee": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_GET_EMPLOYEE_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.list_directories": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_LIST_DIRECTORIES_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.search_directory": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_SEARCH_DIRECTORY_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.get_directory_item": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_GET_DIRECTORY_ITEM_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.list_document_attachments": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_LIST_DOCUMENT_ATTACHMENTS_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.download_document_attachment": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_DOWNLOAD_DOCUMENT_ATTACHMENT_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.search_tasks": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_SEARCH_TASKS_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.get_task": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_GET_TASK_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.list_document_facets": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_LIST_DOCUMENT_FACETS_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.list_recent_documents": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_LIST_RECENT_DOCUMENTS_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.list_saved_search_filters": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_LIST_SAVED_SEARCH_FILTERS_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.list_custom_views": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_LIST_CUSTOM_VIEWS_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.list_department_employees": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_LIST_DEPARTMENT_EMPLOYEES_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.list_document_recipients": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_LIST_DOCUMENT_RECIPIENTS_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.list_document_introductions": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_LIST_DOCUMENT_INTRODUCTIONS_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.list_document_additional_documents": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_LIST_DOCUMENT_ADDITIONAL_DOCUMENTS_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.list_document_comments": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_LIST_DOCUMENT_COMMENTS_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.get_saved_search_filter": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_GET_SAVED_SEARCH_FILTER_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.get_my_work_stats": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_GET_MY_WORK_STATS_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.get_my_queue_counts": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_GET_MY_QUEUE_COUNTS_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.list_document_tasks": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_LIST_DOCUMENT_TASKS_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.list_related_documents": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_LIST_RELATED_DOCUMENTS_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.get_document_process_summary": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(EDMS_GET_DOCUMENT_PROCESS_SUMMARY_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:edms.archive_document": PlatformToolPin(
        side_effect="write",
        schema_fingerprint=schema_fingerprint(EDMS_ARCHIVE_DOCUMENT_SCHEMA),
        risk_tier="high",
        requires_hitl=True,
        irreversible=True,
    ),
    "mcp:edms.create_correspondent": PlatformToolPin(
        side_effect="write",
        schema_fingerprint=schema_fingerprint(EDMS_CREATE_CORRESPONDENT_SCHEMA),
        risk_tier="high",
        requires_hitl=True,
        irreversible=False,
    ),
    "mcp:edms.create_document": PlatformToolPin(
        side_effect="write",
        schema_fingerprint=schema_fingerprint(EDMS_CREATE_DOCUMENT_SCHEMA),
        risk_tier="high",
        requires_hitl=True,
        irreversible=False,
    ),
    "mcp:edms.attach_document_file": PlatformToolPin(
        side_effect="write",
        schema_fingerprint=schema_fingerprint(EDMS_ATTACH_DOCUMENT_FILE_SCHEMA),
        risk_tier="high",
        requires_hitl=True,
        irreversible=False,
    ),
    "mcp:edms.register_document": PlatformToolPin(
        side_effect="write",
        schema_fingerprint=schema_fingerprint(EDMS_REGISTER_DOCUMENT_SCHEMA),
        risk_tier="high",
        requires_hitl=True,
        irreversible=True,
    ),
    "mcp:edms.free_register_document": PlatformToolPin(
        side_effect="write",
        schema_fingerprint=schema_fingerprint(EDMS_FREE_REGISTER_DOCUMENT_SCHEMA),
        risk_tier="high",
        requires_hitl=True,
        irreversible=True,
    ),
    "mcp:edms.bpmn_start_before": PlatformToolPin(
        side_effect="write",
        schema_fingerprint=schema_fingerprint(EDMS_BPMN_START_BEFORE_SCHEMA),
        risk_tier="high",
        requires_hitl=True,
        irreversible=True,
    ),
    "mcp:edms.bpmn_start_after": PlatformToolPin(
        side_effect="write",
        schema_fingerprint=schema_fingerprint(EDMS_BPMN_START_AFTER_SCHEMA),
        risk_tier="high",
        requires_hitl=True,
        irreversible=True,
    ),
    "mcp:analytics.get_sales_metrics": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(ANALYTICS_SALES_METRICS_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:platform.ingest_document": PlatformToolPin(
        side_effect="write",
        schema_fingerprint=schema_fingerprint(PLATFORM_INGEST_DOCUMENT_SCHEMA),
        risk_tier="high",
        requires_hitl=True,
        irreversible=True,
    ),
    "mcp:platform.search_knowledge": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(PLATFORM_SEARCH_KNOWLEDGE_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:platform.search_memory": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(PLATFORM_SEARCH_MEMORY_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:platform.save_memory": PlatformToolPin(
        side_effect="write",
        schema_fingerprint=schema_fingerprint(PLATFORM_SAVE_MEMORY_SCHEMA),
        risk_tier="medium",
        requires_hitl=True,
    ),
    "mcp:platform.forget_memory": PlatformToolPin(
        side_effect="write",
        schema_fingerprint=schema_fingerprint(PLATFORM_FORGET_MEMORY_SCHEMA),
        risk_tier="medium",
        requires_hitl=True,
    ),
    "mcp:platform.extract_transcript_memories": PlatformToolPin(
        side_effect="write",
        schema_fingerprint=schema_fingerprint(PLATFORM_EXTRACT_TRANSCRIPT_MEMORIES_SCHEMA),
        risk_tier="medium",
        requires_hitl=True,
    ),
    "mcp:platform.explain_belief": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(PLATFORM_EXPLAIN_BELIEF_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:platform.memory_audit": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(PLATFORM_MEMORY_AUDIT_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:platform.memory_verify": PlatformToolPin(
        side_effect="write",
        schema_fingerprint=schema_fingerprint(PLATFORM_MEMORY_VERIFY_SCHEMA),
        risk_tier="medium",
        requires_hitl=True,
    ),
    "mcp:platform.graph_query": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(PLATFORM_GRAPH_QUERY_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:platform.skill_reference": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(PLATFORM_SKILL_REFERENCE_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:platform.skill_search": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(PLATFORM_SKILL_SEARCH_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:platform.skill_manage": PlatformToolPin(
        side_effect="write",
        schema_fingerprint=schema_fingerprint(PLATFORM_SKILL_MANAGE_SCHEMA),
        risk_tier="high",
        requires_hitl=True,
    ),
    "mcp:platform.web_fallback": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(PLATFORM_WEB_FALLBACK_SCHEMA),
        risk_tier="medium",
        requires_hitl=False,
    ),
    "mcp:platform.read_attachment": PlatformToolPin(
        side_effect="read",
        schema_fingerprint=schema_fingerprint(PLATFORM_READ_ATTACHMENT_SCHEMA),
        risk_tier="low",
        requires_hitl=False,
    ),
    "mcp:platform.code_execute": PlatformToolPin(
        side_effect="write",
        schema_fingerprint=schema_fingerprint(PLATFORM_CODE_EXECUTE_SCHEMA),
        risk_tier="high",
        requires_hitl=True,
    ),
}


class McpToolRef(BaseModel):
    """Resolved MCP tool identity for ACL / interrupt payloads."""

    model_config = {"frozen": True}

    server_name: str = Field(min_length=1, max_length=128)
    tool_name: str = Field(min_length=1, max_length=128)

    @property
    def acl_key(self) -> str:
        """Canonical allow-list key: mcp:<server>.<tool>."""
        return f"mcp:{self.server_name}.{self.tool_name}"

    @property
    def server_wildcard(self) -> str:
        """Legacy wildcard form — not accepted by ACL (exact pins only)."""
        return f"mcp:{self.server_name}.*"


def mcp_tool_ref(server_name: str, tool_name: str) -> McpToolRef:
    """Build a validated MCP tool reference."""
    return McpToolRef(server_name=server_name, tool_name=tool_name)


def iter_platform_pins() -> tuple[tuple[str, PlatformToolPin], ...]:
    """Stable view of registered platform pins (onboarding / audits)."""
    return tuple(sorted(_PLATFORM_SIDE_EFFECTS.items(), key=lambda item: item[0]))


def pinned_tool_names(server_name: str) -> frozenset[str]:
    """Tool names pinned for one MCP server (gateway allowlist / audits)."""
    prefix = f"mcp:{server_name}."
    return frozenset(key.removeprefix(prefix) for key, _ in iter_platform_pins() if key.startswith(prefix))


# Schemas for Host-local platform discovery (Track B — no HTTP tools/list).
_PLATFORM_INPUT_SCHEMAS: dict[str, dict[str, object]] = {
    "ingest_document": PLATFORM_INGEST_DOCUMENT_SCHEMA,
    "search_knowledge": PLATFORM_SEARCH_KNOWLEDGE_SCHEMA,
    "search_memory": PLATFORM_SEARCH_MEMORY_SCHEMA,
    "save_memory": PLATFORM_SAVE_MEMORY_SCHEMA,
    "forget_memory": PLATFORM_FORGET_MEMORY_SCHEMA,
    "extract_transcript_memories": PLATFORM_EXTRACT_TRANSCRIPT_MEMORIES_SCHEMA,
    "explain_belief": PLATFORM_EXPLAIN_BELIEF_SCHEMA,
    "memory_audit": PLATFORM_MEMORY_AUDIT_SCHEMA,
    "memory_verify": PLATFORM_MEMORY_VERIFY_SCHEMA,
    "graph_query": PLATFORM_GRAPH_QUERY_SCHEMA,
    "skill_reference": PLATFORM_SKILL_REFERENCE_SCHEMA,
    "skill_search": PLATFORM_SKILL_SEARCH_SCHEMA,
    "skill_manage": PLATFORM_SKILL_MANAGE_SCHEMA,
    "web_fallback": PLATFORM_WEB_FALLBACK_SCHEMA,
    "read_attachment": PLATFORM_READ_ATTACHMENT_SCHEMA,
    "code_execute": PLATFORM_CODE_EXECUTE_SCHEMA,
}

_PLATFORM_TOOL_DESCRIPTIONS: dict[str, str] = {
    "ingest_document": "Persist prepared document chunks into the knowledge index (write; HITL).",
    "search_knowledge": "Hybrid search over ingested knowledge chunks (read).",
    "search_memory": "Hybrid search over episodic memory entries (read).",
    "save_memory": "Upsert episodic memory entry (write; HITL).",
    "forget_memory": "Delete episodic memory entry by key (write; HITL).",
    "extract_transcript_memories": ("Enqueue sleep-time extract (transcript → medium via MemoryKeeper; write; HITL)."),
    "explain_belief": ("Explain provenance of one memory entry (origin, trust, created_at, source_task_id)."),
    "memory_audit": ("Owner-scoped listing of low-trust / inferred memory entries for HITL review (read)."),
    "memory_verify": ("Confirm or reject a memory entry trust (confirmed→verified, rejected→quarantined; write; HITL)."),
    "graph_query": (
        "Read-only parameterized Cypher against the knowledge graph "
        "(bi-temporal MemoryFact requires the full ACTIVE_FACT_AS_OF_PREDICATE per alias — "
        "unfiltered or partially filtered reads are refused)."
    ),
    "skill_reference": (
        "Load procedural skill reference.md (or SKILL body) by name; "
        "level-1 catalog is in context key skill_catalog (065 progressive disclosure)."
    ),
    "skill_search": (
        "Rank every procedural skill by the turn's ask (read). Selector for skills the "
        "bounded level-1 catalog could not carry — returns names + descriptions, not bodies."
    ),
    "skill_manage": (
        "Create/update/delete a product procedural skill (write; HITL; "
        "ALLOW_SELF_AUTHORED_SKILLS feature flag; lint + product lock)."
    ),
    "web_fallback": "External web search fallback after local retrieval empty.",
    "read_attachment": (
        "On-demand read of a user-owned attachment (lazy Tesseract/Vision OCR with "
        "write-through cache; call when the attached file list is empty but the user "
        "refers to a document from the dialog)."
    ),
    "code_execute": (
        "Run Python in an isolated one-shot sandbox (stdlib+numpy/pandas; write; HITL; ADR 0029). "
        "Not available to coder agent — user Run / HITL service path only."
    ),
}


def local_capability_tool_descriptors(server_name: str) -> list[MCPToolDescriptor]:
    """Build full tool descriptors from pin SoT (Host-local discovery, no network)."""
    if server_name.strip() != "platform":
        return []
    descriptors: list[MCPToolDescriptor] = []
    for tool_name in sorted(_PLATFORM_INPUT_SCHEMAS):
        schema = _PLATFORM_INPUT_SCHEMAS[tool_name]
        descriptors.append(
            MCPToolDescriptor(
                name=tool_name,
                description=_PLATFORM_TOOL_DESCRIPTIONS.get(tool_name, tool_name),
                input_schema=dict(schema),
            )
        )
    return descriptors


def resolve_platform_pin(
    descriptor: MCPToolDescriptor,
    *,
    server_name: str | None = None,
) -> PlatformToolPin | None:
    """Return matching platform pin or None (unpinned / schema mismatch)."""
    if not server_name:
        return None
    ref = mcp_tool_ref(server_name, descriptor.name)
    pinned = _PLATFORM_SIDE_EFFECTS.get(ref.acl_key)
    if pinned is None:
        return None
    actual = schema_fingerprint(dict(descriptor.input_schema))
    if secrets.compare_digest(actual, pinned.schema_fingerprint):
        return pinned
    return None


class UnpinnedMcpToolError(PermissionError):
    """Raised when ``call_tool`` targets a tool without a matching platform pin."""

    def __init__(self, server_name: str, tool_name: str) -> None:
        self.server_name = server_name
        self.tool_name = tool_name
        super().__init__(
            f"MCP tool mcp:{server_name}.{tool_name} is unpinned or schema-mismatched; "
            "refusing tools/call (pass allow_unpinned=True only after Host HITL)"
        )


def assert_platform_pin_for_call(
    descriptor: MCPToolDescriptor,
    *,
    server_name: str,
    allow_unpinned: bool = False,
) -> PlatformToolPin | None:
    """Registry choke point: pinned schema required unless post-HITL override."""
    pin = resolve_platform_pin(descriptor, server_name=server_name)
    if pin is not None:
        return pin
    if allow_unpinned:
        return None
    raise UnpinnedMcpToolError(server_name, descriptor.name)


def is_tool_invocation_allowed(
    allowed_tools: frozenset[str] | tuple[str, ...],
    *,
    tool_name: str,
    server_name: str | None = None,
    mcp_tool_name: str | None = None,
) -> bool:
    """Return whether the invocation matches AgentConfig.allowed_tools.

    Rules:
    - Exact match on `tool_name` for non-MCP tools.
    - `mcp.call` alone never authorizes a concrete server/tool.
    - MCP requires exact `mcp:<server>.<tool>` (wildcards rejected).
    """
    allowed = frozenset(allowed_tools)
    if tool_name != "mcp.call":
        return tool_name in allowed

    if server_name is None or mcp_tool_name is None:
        return False
    ref = mcp_tool_ref(server_name, mcp_tool_name)
    return ref.acl_key in allowed


def classify_side_effect(
    descriptor: MCPToolDescriptor,
    *,
    server_name: str | None = None,
) -> SideEffectClass:
    """Classify side effects from the platform catalog only (fail closed).

    `descriptor.side_effect` and MCP annotations are untrusted input from the
    server. Known tools are pinned **only** when inputSchema fingerprint matches;
    everything else is ``unknown`` → HITL.
    """
    pinned = resolve_platform_pin(descriptor, server_name=server_name)
    if pinned is not None:
        return pinned.side_effect
    return "unknown"


def classify_risk_tier(
    descriptor: MCPToolDescriptor,
    *,
    side_effect: SideEffectClass | None = None,
    server_name: str | None = None,
) -> ToolRiskTier:
    """Map platform pin risk_tier; else derive from side-effect class."""
    pinned = resolve_platform_pin(descriptor, server_name=server_name)
    if pinned is not None:
        return pinned.risk_tier
    effect = side_effect if side_effect is not None else classify_side_effect(descriptor, server_name=server_name)
    if effect == "write":
        return "high"
    if effect == "unknown":
        return "medium"
    return "low"


def requires_interrupt_before_call(
    side_effect: SideEffectClass,
    *,
    pin: PlatformToolPin | None = None,
) -> bool:
    """Whether human approval is required before the MCP call.

    Prefer explicit ``pin.requires_hitl`` when the tool is platform-pinned.
    Unpinned calls always interrupt — never trust a free-floating side_effect claim.
    """
    _ = side_effect
    if pin is not None:
        return pin.requires_hitl
    return True


def risk_score_for_tier(tier: ToolRiskTier) -> float:
    """Numeric risk for HITL card expiry / escalation policy."""
    if tier == "high":
        return 0.85
    if tier == "medium":
        return 0.55
    return 0.2


def binding_hitl_metadata(
    descriptor: MCPToolDescriptor,
    *,
    server_name: str,
) -> tuple[SideEffectClass, ToolRiskTier, bool]:
    """side_effect, risk_tier, requires_hitl for capability index / planners."""
    pinned = resolve_platform_pin(descriptor, server_name=server_name)
    if pinned is not None:
        return pinned.side_effect, pinned.risk_tier, pinned.requires_hitl
    return "unknown", "medium", True


def binding_hitl_metadata_for_ref(
    *,
    server_name: str,
    tool_name: str,
) -> tuple[SideEffectClass, ToolRiskTier, bool]:
    """Discovery-time HITL hints from platform pin **name** (schema not verified yet).

    Tentative only: execution must ``resolve_platform_pin`` with the full descriptor.
    Never skip an interrupt based solely on this helper — Researcher rechecks fingerprint.
    """
    ref = mcp_tool_ref(server_name, tool_name)
    pinned = _PLATFORM_SIDE_EFFECTS.get(ref.acl_key)
    if pinned is not None:
        return pinned.side_effect, pinned.risk_tier, pinned.requires_hitl
    return "unknown", "medium", True
