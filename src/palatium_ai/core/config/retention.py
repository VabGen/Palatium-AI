# src/palatium_ai/core/config/retention.py

"""Global data retention windows (plans/global-retention.md).

``core`` does not import ``domain`` (000): numbers stay flat here; composition
root builds ``RetentionWindows`` for policies and adapters.
"""

from __future__ import annotations

from pydantic import Field

from .base import BaseConfig


class RetentionConfig(BaseConfig):
    """Env-backed retention schedule; dry-run is the safe default for jobs."""

    session_days: int = Field(default=30, ge=1, le=3650, validation_alias="RETENTION_SESSION_DAYS")
    memory_medium_days: int = Field(
        default=30,
        ge=1,
        le=3650,
        validation_alias="RETENTION_MEMORY_MEDIUM_DAYS",
    )
    memory_episode_days: int = Field(
        default=365,
        ge=1,
        le=3650,
        validation_alias="RETENTION_MEMORY_EPISODE_DAYS",
    )
    memory_pii_days: int = Field(
        default=90,
        ge=1,
        le=3650,
        validation_alias="RETENTION_MEMORY_PII_DAYS",
    )
    memory_inferred_days: int = Field(
        default=7,
        ge=1,
        le=3650,
        validation_alias="RETENTION_MEMORY_INFERRED_DAYS",
        description="ADR 0008: shorter TTL for trust=inferred extract/compact facts.",
    )
    memory_verified_max_days: int = Field(
        default=365,
        ge=1,
        le=3650,
        validation_alias="RETENTION_MEMORY_VERIFIED_MAX_DAYS",
        description=(
            "Absolute ceiling of one verified-fact verification period, measured from the "
            "last explicit human confirmation. Activity/plain re-saves slide inside it; "
            "only «запомни …» / HITL confirm starts a new period."
        ),
    )
    memory_verified_lead_days: int = Field(
        default=30,
        ge=0,
        le=365,
        validation_alias="RETENTION_MEMORY_VERIFIED_LEAD_DAYS",
        description=(
            "Report lead window: the nightly job counts verified facts whose verification "
            "period ends within this many days. Reporting only — it does not extend, "
            "demote or delete anything."
        ),
    )
    attachment_pii_days: int = Field(
        default=90,
        ge=1,
        le=3650,
        validation_alias="RETENTION_ATTACHMENT_PII_DAYS",
    )
    knowledge_orphan_days: int = Field(
        default=7,
        ge=1,
        le=3650,
        validation_alias="RETENTION_KNOWLEDGE_ORPHAN_DAYS",
    )
    graph_pii_days: int = Field(
        default=90,
        ge=1,
        le=3650,
        validation_alias="RETENTION_GRAPH_PII_DAYS",
    )
    audit_hot_days: int = Field(
        default=90,
        ge=1,
        le=3650,
        validation_alias="RETENTION_AUDIT_HOT_DAYS",
    )
    checkpoint_days: int = Field(
        default=30,
        ge=1,
        le=3650,
        validation_alias="RETENTION_CHECKPOINT_DAYS",
    )
    langfuse_days: int = Field(
        default=30,
        ge=1,
        le=3650,
        validation_alias="RETENTION_LANGFUSE_DAYS",
    )
    # Align with existing MCP retention CLI defaults (handbook §15).
    mcp_archive_days: int = Field(
        default=90,
        ge=1,
        le=3650,
        validation_alias="RETENTION_MCP_ARCHIVE_DAYS",
    )
    mcp_purge_years: int = Field(
        default=3,
        ge=1,
        le=50,
        validation_alias="RETENTION_MCP_PURGE_YEARS",
    )
    batch_size: int = Field(
        default=200,
        ge=1,
        le=5000,
        validation_alias="RETENTION_BATCH_SIZE",
    )
    anonymize_grace_days: int = Field(
        default=7,
        ge=0,
        le=90,
        validation_alias="RETENTION_ANONYMIZE_GRACE_DAYS",
    )
    execute: bool = Field(
        default=False,
        validation_alias="RETENTION_EXECUTE",
        description="Destructive job runs require true (or CLI --execute).",
    )
