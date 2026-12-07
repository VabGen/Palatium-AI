# src/palatium_ai/application/services/memory_fact_persistence.py

"""Persist MemoryKeeper facts through platform ``save_memory`` MCP (060/070).

EXCEPTION (020 interactive HITL): sleep-time ``MemoryExtractJob`` writes via the
Host MCP path (actor bind + secret scan + PlatformToolPin), not an interactive
HITL card. Do not move execution to the MCP stub/server.
"""

from __future__ import annotations

import hashlib
import json
import re

from typing import TYPE_CHECKING

from palatium_ai.application.services.memory_extract import MemoryExtractJob
from palatium_ai.application.services.pii_gate import classify_for_write
from palatium_ai.application.tools.mcp import MCPToolCallParams, call_mcp_tool
from palatium_ai.core.logging import get_logger
from palatium_ai.core.security.secret_scanner import SecretScanError, scan_text
from palatium_ai.domain.agents.memory_keeper import MemoryFactCandidate
from palatium_ai.domain.memory.addressing_profile import preferred_name_from_addressing_fact
from palatium_ai.domain.memory.profile_facts import PROFILE_SLOT_KEY, profile_entry_key
from palatium_ai.domain.memory.types import (
    MEMORY_ORIGIN_KEY,
    MEMORY_TRUST_KEY,
    MemoryType,
)
from palatium_ai.domain.policies.memory_namespace import MemoryNamespacePolicy

if TYPE_CHECKING:
    from palatium_ai.domain.ports.mcp import MCPRegistryPort, McpToolCallRecorderPort

logger = get_logger(__name__)

_PLATFORM_SERVER = "platform"
_SAVE_MEMORY_TOOL = "save_memory"
_CANONICAL_MEMORY_TYPES: frozenset[str] = frozenset({"preference", "fact", "incident", "episode"})
_WHITESPACE = re.compile(r"\s+")


class MemoryFactPersistenceService:
    """Write sleep-time memory facts via MCP (audit + RBAC), not direct MemoryPort.put."""

    def __init__(
        self,
        mcp_registry: MCPRegistryPort,
        *,
        mcp_tool_call_repository: McpToolCallRecorderPort | None = None,
    ) -> None:
        self._mcp_registry = mcp_registry
        self._mcp_tool_call_repository = mcp_tool_call_repository

    async def persist_facts(
        self,
        *,
        job: MemoryExtractJob,
        facts: tuple[MemoryFactCandidate, ...],
    ) -> int:
        """Persist ADD-only facts; returns count of successful MCP saves."""
        stored = 0
        for fact in facts:
            entry_key = _memory_key(fact.key_hint, fact.text)
            if await self._persist_one(job=job, fact=fact, entry_key=entry_key):
                stored += 1
        return stored

    async def _persist_one(
        self,
        *,
        job: MemoryExtractJob,
        fact: MemoryFactCandidate,
        entry_key: str,
    ) -> bool:
        text_value = fact.text.strip()
        if not text_value:
            return False
        try:
            scan_text(text_value, field="memory_keeper_fact")
        except SecretScanError:
            logger.warning(
                "memory_fact_persistence.secret_blocked",
                thread_id=job.thread_id,
                task_id=job.task_id,
                entry_key=entry_key,
            )
            return False

        namespace_kind, scope_id = _resolve_fact_scope(fact=fact, job=job)
        user_id = _resolve_save_user_id(job=job, namespace_kind=namespace_kind, scope_id=scope_id)
        if not MemoryNamespacePolicy.mcp_user_scope_consistent(
            namespace_kind=namespace_kind,
            scope_id=scope_id,
            user_id=user_id,
        ):
            logger.warning(
                "memory_fact_persistence.scope_mismatch",
                thread_id=job.thread_id,
                task_id=job.task_id,
                namespace_kind=namespace_kind,
                scope_id=scope_id,
            )
            return False

        memory_type = _canonical_memory_type(fact.kind)
        pii_flag = classify_for_write(text=text_value)
        value = {
            "text": text_value,
            "kind": fact.kind,
            "confidence": fact.confidence,
            "source_task_id": job.task_id,
            "thread_id": job.thread_id,
            "user_id": job.user_id,
            "org_id": job.org_id,
            "contains_pii": pii_flag,
            # Sleep-time extract: inferred until corroboration / HITL (ADR 0008).
            MEMORY_ORIGIN_KEY: "extract",
            MEMORY_TRUST_KEY: "inferred",
        }
        outcome = await call_mcp_tool(
            MCPToolCallParams(
                server_name=_PLATFORM_SERVER,
                tool_name=_SAVE_MEMORY_TOOL,
                arguments={
                    "user_id": user_id,
                    "namespace_kind": namespace_kind,
                    "scope_id": scope_id,
                    "entry_key": entry_key,
                    "value_json": json.dumps(value, ensure_ascii=False),
                    "memory_type": memory_type,
                    "org_id": (job.org_id or "").strip() if namespace_kind == "org" else "",
                },
                actor_user_id=(job.user_id or "").strip(),
                actor_org_id=(job.org_id or "").strip(),
                actor_thread_id=job.thread_id.strip(),
            ),
            self._mcp_registry,
            conversation_id=job.thread_id,
            repository=self._mcp_tool_call_repository,
        )
        if outcome.is_error:
            err_text = ""
            if outcome.content:
                first = outcome.content[0]
                if isinstance(first, dict):
                    err_text = str(first.get("text", ""))[:240]
            logger.warning(
                "memory_fact_persistence.save_failed",
                thread_id=job.thread_id,
                task_id=job.task_id,
                entry_key=entry_key,
                error=err_text,
            )
            return False
        # D4 bridge: addressing preference also upserts the canonical profile key so
        # identity recall and social hints share one SoT (inferred until confirmation).
        await self._mirror_addressing_to_profile(job=job, fact=fact)
        return True

    async def _mirror_addressing_to_profile(
        self,
        *,
        job: MemoryExtractJob,
        fact: MemoryFactCandidate,
    ) -> None:
        name = preferred_name_from_addressing_fact(fact)
        owner = (job.user_id or "").strip()
        if name is None or not owner:
            return
        entry_key = profile_entry_key("user.preferred_name")
        value = {
            "text": f"user.preferred_name: {name}",
            "kind": "preference",
            "confidence": min(1.0, max(0.0, float(fact.confidence))),
            "source_task_id": job.task_id,
            "thread_id": job.thread_id,
            "user_id": owner,
            "org_id": job.org_id,
            "contains_pii": classify_for_write(text=name),
            PROFILE_SLOT_KEY: "user.preferred_name",
            "value": name,
            # Extract ceiling (ADR 0008): never verified from sleep-time alone.
            MEMORY_ORIGIN_KEY: "extract",
            MEMORY_TRUST_KEY: "inferred",
        }
        outcome = await call_mcp_tool(
            MCPToolCallParams(
                server_name=_PLATFORM_SERVER,
                tool_name=_SAVE_MEMORY_TOOL,
                arguments={
                    "user_id": owner,
                    "namespace_kind": "user",
                    "scope_id": owner,
                    "entry_key": entry_key,
                    "value_json": json.dumps(value, ensure_ascii=False),
                    "memory_type": "preference",
                    "org_id": "",
                },
                actor_user_id=owner,
                actor_org_id=(job.org_id or "").strip(),
                actor_thread_id=job.thread_id.strip(),
            ),
            self._mcp_registry,
            conversation_id=job.thread_id,
            repository=self._mcp_tool_call_repository,
        )
        if outcome.is_error:
            logger.warning(
                "memory_fact_persistence.profile_mirror_failed",
                thread_id=job.thread_id,
                task_id=job.task_id,
                entry_key=entry_key,
            )
            return
        logger.info(
            "memory_fact_persistence.profile_mirrored",
            thread_id=job.thread_id,
            task_id=job.task_id,
            entry_key=entry_key,
        )


def _resolve_fact_scope(*, fact: MemoryFactCandidate, job: MemoryExtractJob) -> tuple[str, str]:
    """Map a candidate's sharing tier to MCP namespace_kind + scope_id (060).

    ``scope`` is its own axis (who the memory is shared with); ``kind`` is only the
    content type. Legacy payloads without ``scope`` keep the kind-based routing.
    """
    if fact.scope == "user" and job.user_id:
        return "user", job.user_id.strip()
    if fact.scope == "org" and job.org_id:
        return "org", job.org_id.strip()
    if fact.scope == "thread":
        return "thread", job.thread_id.strip()
    if job.user_id and fact.kind == "preference":
        return "user", job.user_id.strip()
    if job.org_id and fact.kind == "incident":
        return "org", job.org_id.strip()
    return "thread", job.thread_id.strip()


def _resolve_save_user_id(*, job: MemoryExtractJob, namespace_kind: str, scope_id: str) -> str:
    """Actor id for MCP; user namespace must equal scope_id (MEM-HITL-04)."""
    if namespace_kind == "user":
        return scope_id.strip()
    if job.user_id and job.user_id.strip():
        return job.user_id.strip()
    if namespace_kind == "org":
        return f"org:{scope_id}"
    return f"thread:{scope_id}"


def _canonical_memory_type(kind: str) -> MemoryType:
    normalized = kind.strip().lower()
    if normalized in _CANONICAL_MEMORY_TYPES:
        return normalized  # type: ignore[return-value]  # membership не сужает str→MemoryType (017)
    return "fact"


def _memory_key(key_hint: str | None, text: str) -> str:
    # No ``scheme:`` shape — MCP argument_policy treats ``add:`` as a denied URI scheme.
    if key_hint:
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", key_hint.strip().lower()).strip("-")[:80]
        if slug:
            return f"add-{slug}"
    # Deterministic on purpose (M3 audit E3): the queue is at-least-once, so a reclaimed
    # job re-persists the same fact. A random suffix would manufacture a new entry on every
    # retry. Identity scope already comes from the namespace (thread/user/org), so the
    # normalized text digest is enough — whitespace must not split one fact into two keys.
    normalized = _WHITESPACE.sub(" ", text).strip()
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
    return f"add-{digest}"
