# src/palatium_ai/infrastructure/mcp/skill_tool_ops.py

"""In-process skill MCP ops: ``skill_reference`` (M6) + ``skill_search`` + ``skill_manage`` (CMD4)."""

from __future__ import annotations

import json

from typing import TYPE_CHECKING, cast

from palatium_ai.core.logging import get_logger
from palatium_ai.domain.mcp.models import MCPToolResult
from palatium_ai.domain.skills.frontmatter import is_safe_skill_name
from palatium_ai.domain.skills.lint import lint_skill_markdown
from palatium_ai.domain.skills.select import SkillEntry, rank_skill_entries
from palatium_ai.domain.skills.user_skill import (
    merge_skill_summaries,
    user_skill_reference,
    user_skill_summary,
)

if TYPE_CHECKING:
    from palatium_ai.domain.skills.port import SkillCatalogPort, WritableSkillCatalogPort
    from palatium_ai.domain.skills.types import SkillSummary
    from palatium_ai.domain.skills.user_skill import UserSkillStorePort

logger = get_logger(__name__)

_VALID_ACTIONS = frozenset({"create", "update", "delete"})
_FEATURE_DISABLED = "Feature disabled"
_SEARCH_MAX_LIMIT = 10
_SEARCH_DEFAULT_LIMIT = 5
#: Fallback cap for a user skill body when the caller does not pass the configured one.
_DEFAULT_REFERENCE_CHARS = 12_000


async def _user_summaries(
    user_store: UserSkillStorePort | None,
    user_id: str,
) -> tuple[SkillSummary, ...]:
    """The caller's own skills as cards; empty when no store is wired or no actor."""
    uid = (user_id or "").strip()
    if user_store is None or not uid:
        return ()
    records = await user_store.list_skills(user_id=uid)
    return tuple(user_skill_summary(record) for record in records)


async def skill_reference(
    catalog: SkillCatalogPort | None,
    arguments: dict[str, object],
    *,
    user_store: UserSkillStorePort | None = None,
    user_id: str = "",
    reference_max_chars: int = _DEFAULT_REFERENCE_CHARS,
) -> MCPToolResult:
    """Load one skill body; a shipped skill wins, the caller's own is the fallback.

    The product catalog is filesystem-backed and global; a user skill is a row scoped to
    the actor the host published for this call. Product first is deliberate: a stored row
    may never shadow a shipped skill, so a name resolves to the same body everywhere.
    """
    name = arguments.get("name")
    if not isinstance(name, str) or not name.strip():
        return _error_result("Invalid params: name is required")
    safe = name.strip()
    doc = catalog.get_reference(safe) if catalog is not None else None
    origin = "product"
    uid = (user_id or "").strip()
    if doc is None and user_store is not None and uid and is_safe_skill_name(safe):
        record = await user_store.get_skill(user_id=uid, name=safe)
        if record is not None:
            doc = user_skill_reference(record, max_chars=reference_max_chars)
            origin = "user"
    if doc is None:
        if catalog is None and (user_store is None or not uid):
            return _error_result("skill_reference unavailable: skill catalog not configured")
        return _error_result(f"Unknown skill: {safe}")
    payload = {
        "tool": "skill_reference",
        "name": doc.name,
        "kind": doc.kind,
        "origin": origin,
        "truncated": doc.truncated,
        "content": doc.content,
    }
    return MCPToolResult(
        content=[{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        is_error=False,
    )


async def skill_search(
    catalog: SkillCatalogPort | None,
    arguments: dict[str, object],
    *,
    user_store: UserSkillStorePort | None = None,
    user_id: str = "",
) -> MCPToolResult:
    """Rank every skill by the ask; return only matches that clear the selection floor.

    Same scorer as the level-1 catalog assembler and the in-process selector
    (``rank_skill_entries``): a search that ranked differently would hydrate a skill the
    catalog would never have chosen. Bodies stay behind ``skill_reference`` — this is the
    retrieval half of progressive disclosure, not a second copy of the catalog.

    The caller's own skills are ranked in the same list: a skill that only exists as a
    row would otherwise be invisible to the one path that reaches skills the catalog
    compressed away.
    """
    query = arguments.get("query")
    if not isinstance(query, str) or not query.strip():
        return _error_result("Invalid params: query is required")
    base: tuple[SkillSummary, ...] = catalog.list_summaries() if catalog is not None else ()
    own = await _user_summaries(user_store, user_id)
    summaries = merge_skill_summaries(base, own)
    if not summaries:
        return _error_result("skill_search unavailable: skill catalog not configured")
    limit = _parse_search_limit(arguments.get("limit"))
    own_names = {summary.name for summary in own}
    ranked = rank_skill_entries(
        query,
        tuple(SkillEntry(name=s.name, description=s.description, shapes=tuple(s.shapes)) for s in summaries),
    )
    qualified = [entry for entry in ranked if entry.qualified]
    by_name = {summary.name: summary for summary in summaries}
    matches = [
        {
            "name": entry.name,
            "description": by_name[entry.name].description,
            "has_reference": by_name[entry.name].has_reference,
            "origin": "user" if entry.name in own_names else "product",
            "shared": entry.shared,
        }
        for entry in qualified[:limit]
    ]
    payload = {
        "tool": "skill_search",
        "query": query.strip(),
        "total": len(qualified),
        "returned": len(matches),
        "truncated": len(qualified) > len(matches),
        "matches": matches,
    }
    return MCPToolResult(
        content=[{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        is_error=False,
    )


def _parse_search_limit(raw: object) -> int:
    """Clamp ``limit`` to 1..10; a malformed value falls back instead of failing a turn."""
    try:
        value = int(str(raw))
    except TypeError, ValueError:
        return _SEARCH_DEFAULT_LIMIT
    return max(1, min(_SEARCH_MAX_LIMIT, value))


async def skill_manage(
    catalog: SkillCatalogPort | None,
    arguments: dict[str, object],
    *,
    enabled: bool,
) -> MCPToolResult:
    """Create/update/delete a product skill (HITL outside; lint + flag gated)."""
    if not enabled:
        return _error_result(_FEATURE_DISABLED)
    gate = _prepare_manage(catalog, arguments)
    if isinstance(gate, MCPToolResult):
        return gate
    writable, action, skill_name, content = gate
    if action == "delete":
        return await _delete_skill(writable, skill_name=skill_name)
    # ``writable`` is also the read port (WritableSkillCatalogPort extends the read
    # protocol): same object answers "does it exist", so the None-check cannot be lost.
    return await _upsert_skill(
        writable,
        action=action,
        skill_name=skill_name,
        content=content,
    )


def _prepare_manage(
    catalog: SkillCatalogPort | None,
    arguments: dict[str, object],
) -> tuple[WritableSkillCatalogPort, str, str, str] | MCPToolResult:
    if catalog is None:
        return _error_result("skill_manage unavailable: skill catalog not configured")
    writable = _as_writable(catalog)
    if writable is None:
        return _error_result("skill_manage unavailable: catalog is read-only")

    action_raw = arguments.get("action")
    if not isinstance(action_raw, str) or action_raw.strip().lower() not in _VALID_ACTIONS:
        return _error_result("Invalid params: action must be create|update|delete")
    action = action_raw.strip().lower()

    skill_name_raw = arguments.get("skill_name")
    if not isinstance(skill_name_raw, str) or not skill_name_raw.strip():
        return _error_result("Invalid params: skill_name is required")
    skill_name = skill_name_raw.strip()
    if not is_safe_skill_name(skill_name):
        return _error_result("Invalid params: skill_name must match [a-z0-9][a-z0-9_-]{0,63}")

    content_raw = arguments.get("content", "")
    content = content_raw if isinstance(content_raw, str) else ""
    if action in {"create", "update"}:
        description_raw = arguments.get("description", "")
        description = description_raw.strip() if isinstance(description_raw, str) else ""
        lint = lint_skill_markdown(
            content,
            expected_name=skill_name,
            expected_description=description or None,
        )
        if not lint.ok:
            return _error_result("skill lint failed: " + "; ".join(lint.errors))
    return writable, action, skill_name, content


async def _upsert_skill(
    catalog: WritableSkillCatalogPort,
    *,
    action: str,
    skill_name: str,
    content: str,
) -> MCPToolResult:
    existing = catalog.get_reference(skill_name)
    if action == "create" and existing is not None:
        return _error_result(f"skill already exists: {skill_name} (use action=update)")
    if action == "update" and existing is None:
        return _error_result(f"skill not found: {skill_name} (use action=create)")

    try:
        summary = catalog.upsert_skill(name=skill_name, content=content)
    except ValueError as exc:
        return _error_result(str(exc))
    except OSError as exc:
        logger.warning("skill_manage.write_failed", name=skill_name, error=str(exc))
        return _error_result(f"filesystem write failed: {exc}")

    logger.info("skill_managed", action=action, name=summary.name, version=summary.version)
    payload = {
        "tool": "skill_manage",
        "action": action,
        "name": summary.name,
        "version": summary.version,
        "description": summary.description,
        "status": "saved",
    }
    return MCPToolResult(
        content=[{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        is_error=False,
    )


async def _delete_skill(writable: WritableSkillCatalogPort, *, skill_name: str) -> MCPToolResult:
    try:
        deleted = writable.delete_skill(name=skill_name)
    except ValueError as exc:
        return _error_result(str(exc))
    except OSError as exc:
        logger.warning("skill_manage.delete_failed", name=skill_name, error=str(exc))
        return _error_result(f"filesystem delete failed: {exc}")
    if not deleted:
        return _error_result(f"skill not found: {skill_name}")
    logger.info("skill_managed", action="delete", name=skill_name)
    payload = {
        "tool": "skill_manage",
        "action": "delete",
        "name": skill_name,
        "status": "deleted",
    }
    return MCPToolResult(
        content=[{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        is_error=False,
    )


def _as_writable(catalog: SkillCatalogPort) -> WritableSkillCatalogPort | None:
    upsert = getattr(catalog, "upsert_skill", None)
    delete = getattr(catalog, "delete_skill", None)
    if upsert is None or delete is None:
        return None
    return cast("WritableSkillCatalogPort", catalog)


def _error_result(message: str) -> MCPToolResult:
    return MCPToolResult(
        content=[{"type": "text", "text": json.dumps({"error": message}, ensure_ascii=False)}],
        is_error=True,
    )
