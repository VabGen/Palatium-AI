# src/palatium_ai/presentation/api/routers/health.py

"""Health / readiness роуты приложения."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from palatium_ai.core.config import get_settings

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    """Глобальный health-check приложения (liveness)."""
    return {"status": "ok"}


@router.get("/ready")
async def ready() -> dict[str, Any]:
    """Readiness: memory backend + graph/promote pairing (SB4 / Neo4j option A).

    Always returns HTTP 200 with ``status`` ok|degraded so probes can parse body
    without treating a misconfigured local graph as a crash-loop. Operators gate
    on ``status == ok`` in staging/prod (ops-readiness / ops_probe).

    Intentional ``GRAPH_QUERY_BACKEND=in_memory`` is ok; ``in_memory`` with
    ``MEMORY_PROMOTE_ENABLED=true`` is degraded (promote would write a stub).
    """
    settings = get_settings()
    env = settings.app.environment
    graph_backend = settings.memory.graph_query_backend
    memory_backend = settings.memory.backend
    checks: dict[str, object] = {
        "environment": env,
        "memory_backend": memory_backend,
        "graph_query_backend": graph_backend,
        "promote_enabled": settings.memory.promote_enabled,
    }
    warnings: list[str] = []
    # Intentional ``in_memory`` (Neo4j option A) is not a misconfiguration. Promote into
    # a process-local stub is: the job succeeds while long-term facts die on restart.
    if graph_backend == "in_memory" and settings.memory.promote_enabled:
        warnings.append(
            "MEMORY_PROMOTE_ENABLED=true with GRAPH_QUERY_BACKEND=in_memory "
            "(promote writes to a process-local stub; set MEMORY_PROMOTE_ENABLED=false "
            "or GRAPH_QUERY_BACKEND=neo4j)"
        )
    if env in {"staging", "production"} and memory_backend != "postgres":
        warnings.append(f"MEMORY_BACKEND should be postgres in staging/production (got {memory_backend!r})")
    status = "ok" if not warnings else "degraded"
    return {
        "status": status,
        "checks": checks,
        "warnings": warnings,
    }
