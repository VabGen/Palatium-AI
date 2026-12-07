"""GET /ready graph + promote expectations (Neo4j option A)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from palatium_ai.presentation.api.routers import health


def _settings(
    *,
    environment: str,
    graph_query_backend: str,
    promote_enabled: bool,
    memory_backend: str = "postgres",
) -> SimpleNamespace:
    return SimpleNamespace(
        app=SimpleNamespace(environment=environment),
        memory=SimpleNamespace(
            graph_query_backend=graph_query_backend,
            backend=memory_backend,
            promote_enabled=promote_enabled,
        ),
    )


@pytest.mark.asyncio()
async def test_ready_ok_when_in_memory_and_promote_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        health,
        "get_settings",
        lambda: _settings(
            environment="staging",
            graph_query_backend="in_memory",
            promote_enabled=False,
        ),
    )
    body = await health.ready()
    assert body["status"] == "ok"
    assert body["warnings"] == []
    assert body["checks"]["graph_query_backend"] == "in_memory"
    assert body["checks"]["promote_enabled"] is False


@pytest.mark.asyncio()
async def test_ready_degraded_when_in_memory_and_promote_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        health,
        "get_settings",
        lambda: _settings(
            environment="production",
            graph_query_backend="in_memory",
            promote_enabled=True,
        ),
    )
    body = await health.ready()
    assert body["status"] == "degraded"
    assert any("MEMORY_PROMOTE_ENABLED=true" in warning for warning in body["warnings"])
    assert any("GRAPH_QUERY_BACKEND=in_memory" in warning for warning in body["warnings"])


@pytest.mark.asyncio()
async def test_ready_ok_when_neo4j_and_promote_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        health,
        "get_settings",
        lambda: _settings(
            environment="staging",
            graph_query_backend="neo4j",
            promote_enabled=True,
        ),
    )
    body = await health.ready()
    assert body["status"] == "ok"
    assert body["warnings"] == []


@pytest.mark.asyncio()
async def test_ready_still_warns_on_non_postgres_memory_in_staging(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        health,
        "get_settings",
        lambda: _settings(
            environment="staging",
            graph_query_backend="in_memory",
            promote_enabled=False,
            memory_backend="in_memory",
        ),
    )
    body = await health.ready()
    assert body["status"] == "degraded"
    assert any("MEMORY_BACKEND" in warning for warning in body["warnings"])
