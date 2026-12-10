# src/palatium_ai/application/services/mcp_capabilities.py

"""Generic capability discovery and resolution over MCP tools."""

from __future__ import annotations

import re
import time

from typing import TYPE_CHECKING

import structlog

from palatium_ai.domain.integrations.tool_access import connector_server_names
from palatium_ai.domain.mcp.models import MCPCapabilityBinding, MCPToolSummary
from palatium_ai.domain.mcp.tool_policy import binding_hitl_metadata_for_ref
from palatium_ai.domain.policies.retrieval import RetrievalPolicy

if TYPE_CHECKING:
    from palatium_ai.domain.ports.mcp import MCPRegistryPort

logger = structlog.get_logger(__name__)

# Letters (any script) of length >= 3 — ASCII-only left Russian/CJK asks with empty task_terms.
_WORD_PATTERN = re.compile(r"[^\W\d_]{3,}", re.UNICODE)
_DISCOVER_CACHE_TTL_SECONDS = 60.0


class MCPCapabilityIndex:
    """Capability map from MCP tool *summaries* (progressive disclosure; no schema dump)."""

    def __init__(self, registry: MCPRegistryPort, *, cache_ttl_seconds: float = _DISCOVER_CACHE_TTL_SECONDS) -> None:
        self._registry = registry
        self._cache_ttl_seconds = cache_ttl_seconds
        self._cached_bindings: list[MCPCapabilityBinding] | None = None
        self._cached_at: float = 0.0
        #: Servers whose discovery raised during the last pass. A required-MCP turn
        #: with no binding + a degraded server is a degradation, not "nothing found"
        #: (Level 5; the alternative is answering with no data at all).
        self._degraded_servers: tuple[str, ...] = ()

    async def warm_cache(self) -> int:
        """Prefetch capability index at startup (non-blocking for first request)."""
        bindings = await self.discover(force_refresh=True)
        return len(bindings)

    async def resolve_best(
        self,
        task_text: str,
        requested_capabilities: tuple[str, ...],
        *,
        local_retrieval_empty: bool = False,
        answer_source: str = "none",
        allowed_servers: frozenset[str] | None = None,
    ) -> MCPCapabilityBinding | None:
        """Pick best binding: Continuity world (answer_source) then lexical evidence.

        Intent ``candidate_capabilities`` alone must never select a tool — that caused
        false MCP calls on knowledge/rewrite asks that merely tagged ``search``.
        ``answer_source=edms_corpus`` (ADR 0032) is Continuity SoT — bind EDMS even
        when RU ask terms do not overlap English tool descriptors.

        ``allowed_servers`` — гейт коннекторов этого пользователя (S4.4): серверы
        коннекторов вне множества не участвуют в выборе, поэтому «нет подключения,
        но инструмент всё равно выбран» — недостижимое состояние.
        """
        discovered = await self.discover(allowed_servers=allowed_servers)
        # Continuity named the EDMS world → prefer that server before lexical noise.
        if answer_source == "edms_corpus":
            edms_pick = _pick_edms_for_answer_source(task_text, discovered)
            if edms_pick is not None:
                return edms_pick
        pool = discovered
        if answer_source == "knowledge_corpus":
            # Knowledge world must not steal EDMS tools via English descriptor overlap.
            pool = [binding for binding in discovered if binding.server_name != "edms"]
        scored = _score_bindings(
            pool,
            task_text=task_text,
            requested_capabilities=requested_capabilities,
            local_retrieval_empty=local_retrieval_empty,
        )
        # Owner step 1.11: «вопрос о себе + сущность профиля» — это домен, а не совпадение
        # словоформ. Опечатка в «контакты» не должна отнимать единственный инструмент,
        # который отвечает на этот вопрос, поэтому структурный сигнал добавляет
        # get_current_user в пул до выбора (правило живёт в domain/mcp/edms_lexicon).
        from palatium_ai.domain.mcp.edms_lexicon import text_asks_edms_self_profile

        if text_asks_edms_self_profile(task_text) and not any(
            binding.tool_name == "get_current_user" for _score, binding in scored
        ):
            current = next(
                (binding for binding in pool if binding.tool_name == "get_current_user"),
                None,
            )
            if current is not None:
                scored.append((1, current))
        if not scored:
            return None
        preferred = _prefer_edms_among_scored(task_text, scored)
        return preferred if preferred is not None else scored[0][1]

    async def discover(
        self,
        *,
        force_refresh: bool = False,
        allowed_servers: frozenset[str] | None = None,
    ) -> list[MCPCapabilityBinding]:
        """Build capability -> server/tool from summaries (TTL cache).

        ``allowed_servers`` фильтрует **выдачу**, а не кэш: инвентарь серверов один на
        развёртывание, а права — на пользователя, поэтому кэш не должен зависеть от
        того, кто спросил первым. ``None`` — без фильтра (кэш-прогрев, служебные
        вызовы); агентские пути всегда передают множество (S4.4).
        """
        now = time.time()
        if not force_refresh and self._cached_bindings is not None and now - self._cached_at < self._cache_ttl_seconds:
            return _gate_connector_bindings(self._cached_bindings, allowed_servers)

        bindings: list[MCPCapabilityBinding] = []
        server_names = self._registry.list_servers()
        # Sequential: parallel Streamable HTTP discovers race (late JSON-RPC id /
        # cancel) and starve handshake under startup load — one server at a time.
        degraded: list[str] = []
        for server_name in server_names:
            tools = await self._safe_list_summaries(server_name)
            if tools is None:
                degraded.append(server_name)
                continue
            for tool in tools:
                bindings.extend(_summary_to_bindings(server_name, tool))

        self._degraded_servers = tuple(degraded)
        self._cached_bindings = bindings
        self._cached_at = now
        return _gate_connector_bindings(bindings, allowed_servers)

    def degraded_servers(self) -> tuple[str, ...]:
        """Servers that failed discovery in the last pass (empty when all answered)."""
        return self._degraded_servers

    async def _safe_list_summaries(self, server_name: str) -> list[MCPToolSummary] | None:
        """``None`` marks an unreachable server; an empty list is a healthy zero-tool one."""
        try:
            return await self._registry.list_tool_summaries(server_name)
        except Exception as exc:  # noqa: BLE001  # one unreachable MCP server must not fail discovery (070)
            logger.warning(
                "MCP capability discovery skipped server",
                server=server_name,
                error=str(exc),
            )
            return None


def _gate_connector_bindings(
    bindings: list[MCPCapabilityBinding],
    allowed_servers: frozenset[str] | None,
) -> list[MCPCapabilityBinding]:
    """Убрать инструменты коннекторов, которые этому пользователю не разрешены (S4.4).

    Не-коннекторные серверы (edms/analytics/platform) фильтр не трогает: их доступ
    решают HITL-пины и ACL роли, а не связь с внешним аккаунтом.
    """
    if allowed_servers is None:
        return list(bindings)
    connectors = connector_server_names()
    return [binding for binding in bindings if binding.server_name not in connectors or binding.server_name in allowed_servers]


def _summary_to_bindings(server_name: str, tool: MCPToolSummary) -> list[MCPCapabilityBinding]:
    """Extract capability tags from a summary (name/description/property names only)."""
    terms = _extract_summary_terms(tool)
    side_effect, risk_tier, requires_hitl = binding_hitl_metadata_for_ref(
        server_name=server_name,
        tool_name=tool.name,
    )
    return [
        MCPCapabilityBinding(
            capability=term,
            server_name=server_name,
            tool_name=tool.name,
            description=tool.description,
            side_effect=side_effect,
            risk_tier=risk_tier,
            requires_hitl=requires_hitl,
        )
        for term in sorted(terms)
    ]


def _binding_terms(binding: MCPCapabilityBinding) -> set[str]:
    """Lexical terms for scoring a binding against the user ask."""
    parts = [binding.capability, binding.tool_name, binding.description or ""]
    return _extract_terms(" ".join(parts))


def _extract_summary_terms(tool: MCPToolSummary) -> set[str]:
    """Terms from name, description, and schema property *names* (not full schema)."""
    raw_parts = [tool.name, tool.description, *tool.property_names]
    return _extract_terms(" ".join(raw_parts))


def _extract_terms(text: str) -> set[str]:
    """Нормализует текст в множество generic capability terms (any script)."""
    raw_terms = {token.lower().replace("_", " ") for token in _WORD_PATTERN.findall(text)}
    normalized: set[str] = set()
    for term in raw_terms:
        for part in term.split():
            if len(part) >= 3:
                normalized.add(part)
    return normalized


def _normalize_terms(capabilities: tuple[str, ...]) -> set[str]:
    """Нормализует requested capability tags."""
    normalized: set[str] = set()
    for capability in capabilities:
        normalized.update(_extract_terms(capability))
    return normalized


def _score_bindings(
    pool: list[MCPCapabilityBinding],
    *,
    task_text: str,
    requested_capabilities: tuple[str, ...],
    local_retrieval_empty: bool,
) -> list[tuple[int, MCPCapabilityBinding]]:
    """Lexical score bindings; Intent tags boost/penalize, never invent alone."""
    requested = _normalize_terms(requested_capabilities)
    task_terms = _extract_terms(task_text)
    scored: list[tuple[int, MCPCapabilityBinding]] = []
    for binding in pool:
        if RetrievalPolicy.is_last_resort_tool(binding.tool_name):
            gate = RetrievalPolicy.may_bind_tool(
                tool_name=binding.tool_name,
                local_retrieval_empty=local_retrieval_empty,
            )
            if not gate.allowed:
                continue
        overlap = task_terms & _binding_terms(binding)
        if not overlap:
            continue
        score = len(overlap)
        capability = binding.capability.lower()
        if capability in requested:
            score += 10
        elif requested:
            score -= 5
        if score > 0:
            scored.append((score, binding))
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored


def _prefer_edms_among_scored(
    task_text: str,
    scored: list[tuple[int, MCPCapabilityBinding]],
) -> MCPCapabilityBinding | None:
    """UUID / archive-write signals pick among already-scored EDMS bindings (no zero-overlap invent)."""
    from palatium_ai.domain.mcp.edms_lexicon import prefer_edms_tool_name

    edms = [binding for _score, binding in scored if binding.server_name == "edms"]
    if not edms:
        return None
    preferred_name = prefer_edms_tool_name(task_text, {binding.tool_name for binding in edms})
    if preferred_name is None:
        return None
    for binding in edms:
        if binding.tool_name == preferred_name:
            return binding
    return None


def _pick_edms_for_answer_source(
    task_text: str,
    discovered: list[MCPCapabilityBinding],
) -> MCPCapabilityBinding | None:
    """Continuity ``edms_corpus`` → bind an EDMS tool (default ``search_documents``).

    Structural world pick — not Intent invent. ``prefer_edms_tool_name`` still
    routes UUID / archive / employee among the EDMS catalog.
    """
    from palatium_ai.domain.mcp.edms_lexicon import prefer_edms_tool_name

    by_name: dict[str, MCPCapabilityBinding] = {}
    for binding in discovered:
        if binding.server_name == "edms" and binding.tool_name not in by_name:
            by_name[binding.tool_name] = binding
    if not by_name:
        return None
    preferred_name = prefer_edms_tool_name(task_text, set(by_name))
    if preferred_name is not None and preferred_name in by_name:
        return by_name[preferred_name]
    if "search_documents" in by_name:
        return by_name["search_documents"]
    return next(iter(by_name.values()))
