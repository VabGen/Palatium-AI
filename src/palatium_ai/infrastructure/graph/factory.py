# src/palatium_ai/infrastructure/graph/factory.py

"""GraphPort / GraphWritePort factory — shared Neo4j transport when enabled (070 / 060)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from palatium_ai.core.logging import logger
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.graph.port import GraphPort
from palatium_ai.domain.graph.write_port import GraphWritePort
from palatium_ai.infrastructure.graph.in_memory_graph_port import InMemoryGraphPort
from palatium_ai.infrastructure.graph.in_memory_graph_write_port import InMemoryGraphWritePort

if TYPE_CHECKING:
    from palatium_ai.core.config.settings import Settings
    from palatium_ai.domain.ports.retention import GraphFactRetentionPort
    from palatium_ai.infrastructure.graph.neo4j_graph_port import Neo4jDriverTransport


@dataclass(frozen=True, slots=True)
class GraphPorts:
    """Paired read + write ports; one shared Neo4j driver when backend=neo4j."""

    query: GraphPort
    write: GraphWritePort
    _shared_closer: object | None = None

    async def aclose(self) -> None:
        """Close shared transport once (idempotent)."""
        closer = self._shared_closer
        if closer is None:
            for port in (self.query, self.write):
                aclose = getattr(port, "aclose", None)
                if aclose is not None:
                    await aclose()
            return
        aclose = getattr(closer, "aclose", None)
        if aclose is not None:
            await aclose()


def build_graph_ports(settings: Settings) -> GraphPorts:
    """Build query + write ports; share one Neo4j driver when configured."""
    backend = settings.memory.graph_query_backend
    if backend != "neo4j":
        # A chosen in-memory backend is not a degradation: the gauge records the pair so
        # dashboards can tell it apart, and the fallback counter stays untouched.
        agent_metrics.record_memory_graph_backend(configured="in_memory", effective="in_memory")
        return GraphPorts(query=InMemoryGraphPort(), write=InMemoryGraphWritePort())

    try:
        transport = _build_neo4j_transport(settings)
    except ImportError as exc:
        logger.warning("Neo4j graph ports unavailable; using in-memory stubs", error=str(exc))
        return _degraded_graph_ports(reason="import_error")
    except ValueError as exc:
        logger.warning("Neo4j graph ports unavailable; using in-memory stubs", error=str(exc))
        return _degraded_graph_ports(reason="invalid_config")
    if transport is None:
        logger.warning("GRAPH_QUERY_BACKEND=neo4j but GRAPHITI_NEO4J_PASSWORD unset; using in-memory graph ports")
        return _degraded_graph_ports(reason="missing_password")

    from palatium_ai.infrastructure.graph.neo4j_graph_port import Neo4jGraphPort
    from palatium_ai.infrastructure.graph.neo4j_graph_write_port import Neo4jGraphWritePort

    logger.info("GraphPorts: Neo4j (shared driver)", uri=settings.memory.graphiti_neo4j_uri)
    agent_metrics.record_memory_graph_backend(configured="neo4j", effective="neo4j")
    return GraphPorts(
        query=Neo4jGraphPort(transport),
        write=Neo4jGraphWritePort(transport),
        _shared_closer=transport,
    )


def _degraded_graph_ports(*, reason: str) -> GraphPorts:
    """In-memory ports for a *requested* Neo4j backend — counted, never silent.

    The user-visible turn does not change when this happens: answers still come back, only
    the long-term tier is missing. That is exactly why the degradation needs a series —
    the boot-time log line is gone by the time anyone looks at recall quality.
    """
    agent_metrics.record_memory_graph_fallback(reason=reason)
    agent_metrics.record_memory_graph_backend(configured="neo4j", effective="in_memory")
    return GraphPorts(query=InMemoryGraphPort(), write=InMemoryGraphWritePort())


def _build_neo4j_transport(settings: Settings) -> Neo4jDriverTransport | None:
    """One Neo4j transport, or ``None`` when the backend/password does not allow a real one."""
    password = _neo4j_password(settings)
    if not password.strip():
        return None
    from palatium_ai.infrastructure.graph.neo4j_graph_port import Neo4jDriverTransport

    return Neo4jDriverTransport(
        uri=settings.memory.graphiti_neo4j_uri,
        user=settings.memory.graphiti_neo4j_user,
        password=password,
    )


def build_graph_fact_retention_port(settings: Settings) -> GraphFactRetentionPort | None:
    """Graph surface for the ``neo4j_memory_fact`` retention class, or ``None``.

    ``None`` means "no graph to retain": an in-memory backend, or a Neo4j backend without a
    password. The caller registers a skip handler instead of silently dropping the class
    from the report (``jobs.retention._handlers_for``).

    The returned port owns its driver — the retention CLI builds it per run and closes it
    in ``finally``; it is deliberately not shared with the request-path ``GraphPorts``.
    """
    if settings.memory.graph_query_backend != "neo4j":
        return None
    try:
        transport = _build_neo4j_transport(settings)
    except ImportError as exc:
        logger.warning("graph fact retention disabled", error=str(exc))
        agent_metrics.record_memory_graph_fallback(reason="import_error")
        return None
    except ValueError as exc:
        logger.warning("graph fact retention disabled", error=str(exc))
        agent_metrics.record_memory_graph_fallback(reason="invalid_config")
        return None
    if transport is None:
        # Retention runs in its own process, so the API's boot warning is not there to be
        # read: without this counter the class would just be skipped in the report. The
        # reason stays specific when it is nameable (an empty password) — that is the fix
        # the operator actually owes.
        reason = "missing_password" if not _neo4j_password(settings).strip() else "retention_no_transport"
        agent_metrics.record_memory_graph_fallback(reason=reason)
        return None
    from palatium_ai.infrastructure.graph.neo4j_graph_write_port import Neo4jGraphWritePort

    return Neo4jGraphWritePort(transport)


def build_graph_port(settings: Settings) -> GraphPort:
    """Select GraphPort backend (compat wrapper around ``build_graph_ports``)."""
    return build_graph_ports(settings).query


def build_graph_write_port(settings: Settings) -> GraphWritePort:
    """Select GraphWritePort for promote (compat wrapper; prefer ``build_graph_ports``)."""
    return build_graph_ports(settings).write


def _neo4j_password(settings: Settings) -> str:
    if settings.memory.graphiti_neo4j_password is None:
        return ""
    return settings.memory.graphiti_neo4j_password.get_secret_value()
