# src/palatium_ai/domain/mcp/platform_schemas.py

"""Frozen pydantic I/O for canonical platform MCP tools (070).

Stubs import this module for tools/list pins; Host executes via PlatformToolHandler.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from palatium_ai.domain.mcp.external_schemas import pinned_input_schema


class PlatformIngestDocumentInput(BaseModel):
    """Input for ``mcp:platform.ingest_document`` (write; HITL required)."""

    model_config = ConfigDict(frozen=True)

    user_id: str = Field(
        min_length=1,
        max_length=128,
        description="Owner user id for RLS-scoped knowledge writes.",
    )
    thread_id: str = Field(
        min_length=1,
        max_length=128,
        description="Conversation thread that owns the ingested document.",
    )
    document_id: str = Field(
        default="",
        max_length=128,
        description="Optional stable document identifier.",
    )
    chunks_json: str = Field(
        min_length=2,
        max_length=500_000,
        description="JSON array of {index,text,contextual_prefix} chunk payloads.",
    )


PLATFORM_INGEST_DOCUMENT_SCHEMA = pinned_input_schema(PlatformIngestDocumentInput)


class PlatformSearchKnowledgeInput(BaseModel):
    """Input for ``mcp:platform.search_knowledge`` (read)."""

    model_config = ConfigDict(frozen=True)

    user_id: str = Field(
        min_length=1,
        max_length=128,
        description="Owner user id for RLS-scoped knowledge reads.",
    )
    query: str = Field(
        min_length=1,
        max_length=500,
        description="Natural-language search query over ingested knowledge chunks.",
    )
    thread_id: str = Field(
        default="",
        max_length=128,
        description="Optional thread scope; empty searches all user knowledge.",
    )
    limit: str = Field(
        default="8",
        max_length=2,
        description="Max hits to return (1-32), encoded as string for MCP schema.",
    )
    project_id: str = Field(
        default="",
        max_length=64,
        description="Optional project KB scope; filters source_document_id prefix project:<id>:",
    )
    document_id: str = Field(
        default="",
        max_length=128,
        description="Optional exact source_document_id filter (attachment UUID or project:<id>:<hex>).",
    )


PLATFORM_SEARCH_KNOWLEDGE_SCHEMA = pinned_input_schema(PlatformSearchKnowledgeInput)


class PlatformSearchMemoryInput(BaseModel):
    """Input for ``mcp:platform.search_memory`` (read)."""

    model_config = ConfigDict(frozen=True)

    user_id: str = Field(min_length=1, max_length=128, description="Owner user id for RLS-scoped memory reads.")
    query: str = Field(min_length=1, max_length=500, description="Search query over episodic memory.")
    thread_id: str = Field(default="", max_length=128, description="Optional thread scope.")
    org_id: str = Field(default="", max_length=128, description="Optional org scope.")
    limit: str = Field(default="8", max_length=2, description="Max hits (1-32) as string.")


class PlatformSaveMemoryInput(BaseModel):
    """Input for ``mcp:platform.save_memory`` (write; HITL required)."""

    model_config = ConfigDict(frozen=True)

    user_id: str = Field(min_length=1, max_length=128)
    namespace_kind: str = Field(min_length=1, max_length=16, description="thread|user|org")
    scope_id: str = Field(min_length=1, max_length=128, description="thread_id, user_id, or org_id")
    entry_key: str = Field(min_length=1, max_length=256)
    value_json: str = Field(min_length=2, max_length=50_000, description="JSON object with required text field.")
    memory_type: str = Field(default="fact", max_length=16, description="preference|fact|incident|episode")
    org_id: str = Field(
        default="",
        max_length=128,
        description="Required when namespace_kind=org; must equal scope_id.",
    )


class PlatformForgetMemoryInput(BaseModel):
    """Input for ``mcp:platform.forget_memory`` (write; HITL required)."""

    model_config = ConfigDict(frozen=True)

    user_id: str = Field(min_length=1, max_length=128)
    namespace_kind: str = Field(min_length=1, max_length=16)
    scope_id: str = Field(min_length=1, max_length=128)
    entry_key: str = Field(min_length=1, max_length=256)
    org_id: str = Field(
        default="",
        max_length=128,
        description="Required when namespace_kind=org; must equal scope_id.",
    )


class PlatformExtractTranscriptMemoriesInput(BaseModel):
    """Input for ``mcp:platform.extract_transcript_memories``.

    Enqueues sleep-time **extract** (MemoryKeeper → medium), not graph promote.
    """

    model_config = ConfigDict(frozen=True)

    user_id: str = Field(min_length=1, max_length=128)
    thread_id: str = Field(min_length=1, max_length=128)
    task_id: str = Field(default="", max_length=128, description="Optional extract job id; auto-generated if empty.")
    org_id: str = Field(default="", max_length=128)


PLATFORM_SEARCH_MEMORY_SCHEMA = pinned_input_schema(PlatformSearchMemoryInput)
PLATFORM_SAVE_MEMORY_SCHEMA = pinned_input_schema(PlatformSaveMemoryInput)
PLATFORM_FORGET_MEMORY_SCHEMA = pinned_input_schema(PlatformForgetMemoryInput)
PLATFORM_EXTRACT_TRANSCRIPT_MEMORIES_SCHEMA = pinned_input_schema(PlatformExtractTranscriptMemoriesInput)


class PlatformExplainBeliefInput(BaseModel):
    """Input for ``mcp:platform.explain_belief`` (read; provenance of one entry)."""

    model_config = ConfigDict(frozen=True)

    user_id: str = Field(min_length=1, max_length=128)
    namespace_kind: str = Field(min_length=1, max_length=16, description="thread|user|org")
    scope_id: str = Field(min_length=1, max_length=128, description="thread_id, user_id, or org_id")
    entry_key: str = Field(min_length=1, max_length=256)
    org_id: str = Field(
        default="",
        max_length=128,
        description="Required when namespace_kind=org; must equal scope_id.",
    )


class PlatformMemoryAuditInput(BaseModel):
    """Input for ``mcp:platform.memory_audit`` (read; owner-scoped low-trust listing)."""

    model_config = ConfigDict(frozen=True)

    user_id: str = Field(min_length=1, max_length=128, description="Owner user id (RLS / ACL scope).")
    thread_id: str = Field(
        default="",
        max_length=128,
        description="Optional thread namespace to include alongside user scope.",
    )
    org_id: str = Field(default="", max_length=128, description="Optional org namespace to include.")
    trust_filter: str = Field(
        default="low",
        max_length=16,
        description="low|inferred|quarantined|all — default low = inferred+quarantined.",
    )
    origin_filter: str = Field(
        default="",
        max_length=16,
        description="Optional origin filter (user_hitl|extract|compact|system|legacy); empty = any.",
    )
    limit: str = Field(default="32", max_length=3, description="Max rows (1-128) as string.")


class PlatformMemoryVerifyInput(BaseModel):
    """Input for ``mcp:platform.memory_verify`` (write; HITL required)."""

    model_config = ConfigDict(frozen=True)

    user_id: str = Field(min_length=1, max_length=128)
    namespace_kind: str = Field(min_length=1, max_length=16, description="thread|user|org")
    scope_id: str = Field(min_length=1, max_length=128)
    entry_key: str = Field(min_length=1, max_length=256)
    verdict: str = Field(
        min_length=1,
        max_length=16,
        description="confirmed → trust=verified; rejected → trust=quarantined.",
    )
    org_id: str = Field(
        default="",
        max_length=128,
        description="Required when namespace_kind=org; must equal scope_id.",
    )


PLATFORM_EXPLAIN_BELIEF_SCHEMA = pinned_input_schema(PlatformExplainBeliefInput)
PLATFORM_MEMORY_AUDIT_SCHEMA = pinned_input_schema(PlatformMemoryAuditInput)
PLATFORM_MEMORY_VERIFY_SCHEMA = pinned_input_schema(PlatformMemoryVerifyInput)


class PlatformGraphQueryInput(BaseModel):
    """Input for ``mcp:platform.graph_query`` (read-only parameterized Cypher)."""

    model_config = ConfigDict(frozen=True)

    user_id: str = Field(min_length=1, max_length=128, description="Tenant user id injected as $user_id when absent.")
    cypher: str = Field(
        min_length=1,
        max_length=8_000,
        description=(
            "Read-only Cypher with $param placeholders (no string concat). "
            "Reads of :MemoryFact must carry the full bi-temporal predicate for every fact alias "
            "(valid_at/invalid_at/expired_at + datetime($as_of)) — binding $as_of without filtering "
            "on it is refused; $as_of defaults to now."
        ),
    )
    params_json: str = Field(
        default="{}",
        max_length=50_000,
        description="JSON object of Cypher $params.",
    )
    as_of: str = Field(
        default="",
        max_length=40,
        description="ISO-8601 UTC moment for temporal reads; empty → now. Injected as $as_of.",
    )
    limit: str = Field(default="25", max_length=3, description="Max rows (1-100) as string.")


class PlatformWebFallbackInput(BaseModel):
    """Input for ``mcp:platform.web_fallback`` (external read; last resort)."""

    model_config = ConfigDict(frozen=True)

    user_id: str = Field(min_length=1, max_length=128)
    query: str = Field(min_length=1, max_length=500, description="Web search query after local retrieval empty.")
    max_results: str = Field(default="5", max_length=2, description="Max hits (1-10) as string.")


class PlatformSkillReferenceInput(BaseModel):
    """Input for ``mcp:platform.skill_reference`` (read; progressive disclosure)."""

    model_config = ConfigDict(frozen=True)

    name: str = Field(
        min_length=1,
        max_length=64,
        description="Skill id from skill_catalog (SKILL.md frontmatter.name).",
    )


class PlatformSkillSearchInput(BaseModel):
    """Input for ``mcp:platform.skill_search`` (read; progressive-disclosure retrieval).

    The level-1 catalog is a bounded prompt string. Once a skill does not fit it, the
    selector (which reads only that string) can never reach the skill again — a silent
    capability loss. ``skill_search`` ranks the *whole* index by the turn's ask, so the
    catalog stays compact without deciding which skills exist (ADR-0016).
    """

    model_config = ConfigDict(frozen=True)

    query: str = Field(
        min_length=1,
        max_length=500,
        description="The turn's ask (user words). Ranked against every skill description.",
    )
    limit: str = Field(default="5", max_length=2, description="Max matches (1-10) as string.")


class PlatformSkillManageInput(BaseModel):
    """Input for ``mcp:platform.skill_manage`` (write; HITL; feature-flagged)."""

    model_config = ConfigDict(frozen=True)

    action: str = Field(
        min_length=1,
        max_length=16,
        description="create|update|delete",
    )
    skill_name: str = Field(
        min_length=1,
        max_length=64,
        description="Skill id; must match frontmatter.name for create/update.",
    )
    content: str = Field(
        default="",
        max_length=30_000,
        description="Full SKILL.md markdown with YAML frontmatter (create/update).",
    )
    description: str = Field(
        default="",
        max_length=500,
        description="Optional; when set must equal frontmatter.description.",
    )


class PlatformReadAttachmentInput(BaseModel):
    """Input for ``mcp:platform.read_attachment`` (read; lazy OCR write-through)."""

    model_config = ConfigDict(frozen=True)

    user_id: str = Field(
        min_length=1,
        max_length=128,
        description="Owner user id for RLS-scoped attachment reads.",
    )
    attachment_id: str = Field(
        min_length=36,
        max_length=36,
        description="UUID of the attachment to read (owner-scoped).",
    )
    max_chars: str = Field(
        default="32000",
        max_length=6,
        description="Max characters to return (1-500000), string-encoded for MCP.",
    )
    offset: str = Field(
        default="0",
        max_length=8,
        description="Character offset into extracted text (string-encoded).",
    )
    force_ocr: str = Field(
        default="false",
        max_length=5,
        description="If true, bypass derived-text cache and re-run DocumentParserPort.",
    )


PLATFORM_GRAPH_QUERY_SCHEMA = pinned_input_schema(PlatformGraphQueryInput)
PLATFORM_WEB_FALLBACK_SCHEMA = pinned_input_schema(PlatformWebFallbackInput)
PLATFORM_SKILL_REFERENCE_SCHEMA = pinned_input_schema(PlatformSkillReferenceInput)
PLATFORM_SKILL_SEARCH_SCHEMA = pinned_input_schema(PlatformSkillSearchInput)
PLATFORM_SKILL_MANAGE_SCHEMA = pinned_input_schema(PlatformSkillManageInput)
PLATFORM_READ_ATTACHMENT_SCHEMA = pinned_input_schema(PlatformReadAttachmentInput)


class PlatformCodeExecuteInput(BaseModel):
    """Input for ``mcp:platform.code_execute`` (write/execute; HITL + sandbox, ADR 0029)."""

    model_config = ConfigDict(frozen=True)

    user_id: str = Field(min_length=1, max_length=128, description="Owner user id (audit / RLS).")
    thread_id: str = Field(min_length=1, max_length=128, description="Conversation thread.")
    source_text: str = Field(
        min_length=1,
        max_length=200_000,
        description="Python source to run in the one-shot sandbox.",
    )
    code_sha256: str = Field(
        min_length=64,
        max_length=64,
        description="SHA-256 hex of source_text; must match at execute time.",
    )
    image_digest: str = Field(
        min_length=1,
        max_length=256,
        description="Allow-listed sandbox image digest/tag.",
    )
    job_id: str = Field(min_length=1, max_length=64, description="Fencing / idempotency job id.")
    attachment_ids_json: str = Field(
        default="[]",
        max_length=8_000,
        description="JSON array of attachment UUID strings (explicit user selection).",
    )
    timeout_seconds: str = Field(default="10", max_length=3, description="Wall-clock timeout.")
    memory_mb: str = Field(default="512", max_length=4, description="Memory limit in MiB.")
    cpus: str = Field(default="1.0", max_length=8, description="CPU limit.")
    pids_limit: str = Field(default="64", max_length=3, description="PIDs limit.")
    max_stdout_bytes: str = Field(default="65536", max_length=8, description="Stdout/stderr cap.")
    max_artifact_bytes: str = Field(default="2097152", max_length=10, description="Artifacts cap.")


PLATFORM_CODE_EXECUTE_SCHEMA = pinned_input_schema(PlatformCodeExecuteInput)


class PlatformReadAttachmentOutput(BaseModel):
    """Frozen envelope for ``mcp:platform.read_attachment`` results (output validate, 070)."""

    model_config = ConfigDict(frozen=True)

    tool: Literal["read_attachment"] = "read_attachment"
    attachment_id: str = Field(min_length=36, max_length=36)
    filename: str = Field(default="", max_length=512)
    mime_type: str = Field(default="", max_length=255)
    truncated: bool = False
    offset: int = Field(default=0, ge=0)
    total_chars: int = Field(default=0, ge=0)
    ocr_applied: bool = False
    ocr_cached: bool = False
    # Optional telemetry: ``AttachmentReadResult.ocr_engine``/``extract_status`` are ``| None``,
    # and a text-ok cache hit really has no OCR engine. Declaring them ``str`` made the frozen
    # envelope reject every live payload (``"ocr_engine": null``), which silently unplugged the
    # evidence measurement downstream (H0 audit T7).
    ocr_engine: str | None = Field(default=None, max_length=64)
    extract_status: str | None = Field(default=None, max_length=64)
    notice: str | None = None
    fenced_text: str = Field(default="", max_length=600_000)


class PlatformSearchKnowledgeOutput(BaseModel):
    """Minimal frozen envelope for ``search_knowledge`` hit payloads (output validate)."""

    model_config = ConfigDict(frozen=True)

    hit_count: int = Field(default=0, ge=0)
    hits: tuple[dict[str, object], ...] = ()
    #: Present only when the search returned nothing: does the scope hold any document at
    #: all? ``None`` = the port did not probe (older callers / non-search envelopes).
    corpus_documents: bool | None = None


__all__ = [
    "PLATFORM_CODE_EXECUTE_SCHEMA",
    "PLATFORM_EXPLAIN_BELIEF_SCHEMA",
    "PLATFORM_EXTRACT_TRANSCRIPT_MEMORIES_SCHEMA",
    "PLATFORM_FORGET_MEMORY_SCHEMA",
    "PLATFORM_GRAPH_QUERY_SCHEMA",
    "PLATFORM_INGEST_DOCUMENT_SCHEMA",
    "PLATFORM_MEMORY_AUDIT_SCHEMA",
    "PLATFORM_MEMORY_VERIFY_SCHEMA",
    "PLATFORM_READ_ATTACHMENT_SCHEMA",
    "PLATFORM_SAVE_MEMORY_SCHEMA",
    "PLATFORM_SEARCH_KNOWLEDGE_SCHEMA",
    "PLATFORM_SEARCH_MEMORY_SCHEMA",
    "PLATFORM_SKILL_MANAGE_SCHEMA",
    "PLATFORM_SKILL_REFERENCE_SCHEMA",
    "PLATFORM_SKILL_SEARCH_SCHEMA",
    "PLATFORM_WEB_FALLBACK_SCHEMA",
    "PlatformCodeExecuteInput",
    "PlatformExplainBeliefInput",
    "PlatformExtractTranscriptMemoriesInput",
    "PlatformForgetMemoryInput",
    "PlatformGraphQueryInput",
    "PlatformIngestDocumentInput",
    "PlatformMemoryAuditInput",
    "PlatformMemoryVerifyInput",
    "PlatformReadAttachmentInput",
    "PlatformReadAttachmentOutput",
    "PlatformSaveMemoryInput",
    "PlatformSearchKnowledgeInput",
    "PlatformSearchKnowledgeOutput",
    "PlatformSearchMemoryInput",
    "PlatformSkillManageInput",
    "PlatformSkillReferenceInput",
    "PlatformSkillSearchInput",
    "PlatformWebFallbackInput",
]
