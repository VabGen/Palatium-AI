"""Unit tests for GraphPort / GraphWritePort factory (shared driver)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from prometheus_client import REGISTRY
from pydantic import SecretStr

from palatium_ai.core.config.settings import Settings
from palatium_ai.core.observability import metrics as metrics_module
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.infrastructure.graph import factory as graph_factory
from palatium_ai.infrastructure.graph.factory import (
    build_graph_fact_retention_port,
    build_graph_port,
    build_graph_ports,
    build_graph_write_port,
)
from palatium_ai.infrastructure.graph.in_memory_graph_port import InMemoryGraphPort
from palatium_ai.infrastructure.graph.in_memory_graph_write_port import InMemoryGraphWritePort
from palatium_ai.infrastructure.graph.neo4j_graph_write_port import Neo4jGraphWritePort

if TYPE_CHECKING:
    import pytest

# The closed set comes from the module under test, so a reason added later is included in
# the "nothing fired" sum automatically instead of silently escaping the assertion.
# ``other`` is the bucket a caller outside the set would land in.
_FALLBACK_REASONS = (*sorted(metrics_module._MEMORY_GRAPH_FALLBACK_REASONS), "other")


def test_build_graph_port_defaults_to_in_memory() -> None:
    settings = Settings()
    port = build_graph_port(settings)
    assert isinstance(port, InMemoryGraphPort)


def test_build_graph_ports_pairs_in_memory() -> None:
    settings = Settings()
    ports = build_graph_ports(settings)
    assert isinstance(ports.query, InMemoryGraphPort)
    assert isinstance(ports.write, InMemoryGraphWritePort)
    assert ports._shared_closer is None


def test_build_graph_write_port_defaults_to_in_memory() -> None:
    settings = Settings()
    assert isinstance(build_graph_write_port(settings), InMemoryGraphWritePort)


def _with_memory(settings: Settings, **updates: object) -> Settings:
    return settings.model_copy(update={"memory": settings.memory.model_copy(update=updates)})


def test_graph_fact_retention_port_does_not_exist_without_a_graph() -> None:
    assert build_graph_fact_retention_port(Settings()) is None


def test_graph_fact_retention_port_is_absent_when_neo4j_has_no_password() -> None:
    """No password means the in-memory fallback; retention must not pretend otherwise."""
    settings = _with_memory(
        Settings(),
        graph_query_backend="neo4j",
        graphiti_neo4j_password=None,
    )
    assert build_graph_fact_retention_port(settings) is None


def test_graph_fact_retention_port_wraps_the_write_port(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = object()  # never used: the factory only has to wire it in
    monkeypatch.setattr(graph_factory, "_build_neo4j_transport", lambda _settings: transport)
    settings = _with_memory(Settings(), graph_query_backend="neo4j")

    port = build_graph_fact_retention_port(settings)

    assert isinstance(port, Neo4jGraphWritePort)


# --- silent-degradation telemetry (graph tier) -----------------------------------------
# `GRAPH_QUERY_BACKEND=neo4j` with no password used to be a boot-time warning and nothing
# else: the API answered, recall just lost the long-term tier. These tests pin both halves
# of the signal and, equally important, the case that must stay *quiet*.


def test_in_memory_backend_by_configuration_does_not_count_as_degradation() -> None:
    """A dev box that never asked for Neo4j must not look like a broken production."""
    settings = Settings()
    assert settings.memory.graph_query_backend != "neo4j"

    before = sum(agent_metrics.memory_graph_fallback_count(reason) for reason in _FALLBACK_REASONS)
    build_graph_ports(settings)
    after = sum(agent_metrics.memory_graph_fallback_count(reason) for reason in _FALLBACK_REASONS)

    assert after == before, "backend=in_memory is a choice, not a fallback"
    assert agent_metrics.memory_graph_backend() == ("in_memory", "in_memory")


def test_neo4j_without_password_records_missing_password() -> None:
    settings = _with_memory(Settings(), graph_query_backend="neo4j", graphiti_neo4j_password=None)
    before = agent_metrics.memory_graph_fallback_count("missing_password")

    ports = build_graph_ports(settings)

    assert isinstance(ports.query, InMemoryGraphPort)
    assert isinstance(ports.write, InMemoryGraphWritePort)
    assert agent_metrics.memory_graph_fallback_count("missing_password") == before + 1
    assert agent_metrics.memory_graph_backend() == ("neo4j", "in_memory")


def test_import_error_records_its_own_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise(_settings: Settings) -> object:
        raise ImportError("neo4j driver not installed")

    monkeypatch.setattr(graph_factory, "_build_neo4j_transport", _raise)
    settings = _with_memory(Settings(), graph_query_backend="neo4j")
    before_import = agent_metrics.memory_graph_fallback_count("import_error")
    before_password = agent_metrics.memory_graph_fallback_count("missing_password")

    assert isinstance(build_graph_ports(settings).query, InMemoryGraphPort)

    assert agent_metrics.memory_graph_fallback_count("import_error") == before_import + 1
    assert agent_metrics.memory_graph_fallback_count("missing_password") == before_password, (
        "the reason must name the actual fix; an import failure is not a missing secret"
    )
    assert agent_metrics.memory_graph_backend() == ("neo4j", "in_memory")


def test_value_error_records_invalid_config(monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise(_settings: Settings) -> object:
        raise ValueError("GRAPHITI_NEO4J_URI must be bolt://…")

    monkeypatch.setattr(graph_factory, "_build_neo4j_transport", _raise)
    settings = _with_memory(Settings(), graph_query_backend="neo4j")
    before = agent_metrics.memory_graph_fallback_count("invalid_config")
    before_import = agent_metrics.memory_graph_fallback_count("import_error")

    assert isinstance(build_graph_ports(settings).query, InMemoryGraphPort)
    assert agent_metrics.memory_graph_fallback_count("invalid_config") == before + 1
    # A malformed URI is not an ImportError, and the labels must not blur together.
    assert agent_metrics.memory_graph_fallback_count("import_error") == before_import


def test_a_real_neo4j_build_records_the_effective_pair_and_no_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = object()
    monkeypatch.setattr(graph_factory, "_build_neo4j_transport", lambda _settings: transport)
    settings = _with_memory(Settings(), graph_query_backend="neo4j")
    before = sum(agent_metrics.memory_graph_fallback_count(reason) for reason in _FALLBACK_REASONS)

    ports = build_graph_ports(settings)

    assert ports._shared_closer is transport
    assert sum(agent_metrics.memory_graph_fallback_count(reason) for reason in _FALLBACK_REASONS) == before
    assert agent_metrics.memory_graph_backend() == ("neo4j", "neo4j")


def test_retention_records_why_it_has_no_graph() -> None:
    """Retention is a separate process: its skip must not depend on someone reading a log."""
    settings = _with_memory(Settings(), graph_query_backend="neo4j", graphiti_neo4j_password=None)
    before = agent_metrics.memory_graph_fallback_count("missing_password")

    assert build_graph_fact_retention_port(settings) is None
    assert agent_metrics.memory_graph_fallback_count("missing_password") == before + 1


def test_retention_names_an_unnamed_missing_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    """Password is set but the transport still came back empty: name the gap, not the secret."""
    monkeypatch.setattr(graph_factory, "_build_neo4j_transport", lambda _settings: None)
    settings = _with_memory(Settings(), graph_query_backend="neo4j", graphiti_neo4j_password=SecretStr("placeholder"))
    before = agent_metrics.memory_graph_fallback_count("retention_no_transport")
    before_password = agent_metrics.memory_graph_fallback_count("missing_password")

    assert build_graph_fact_retention_port(settings) is None
    assert agent_metrics.memory_graph_fallback_count("retention_no_transport") == before + 1
    # A password *is* set, so blaming the secret would send the operator to the wrong place.
    assert agent_metrics.memory_graph_fallback_count("missing_password") == before_password


# --- the gauge is a *pair*, so exactly one of them may be 1 ------------------------------
_SERIES = "palatium_memory_graph_backend"


def _gauge(configured: str, effective: str) -> float:
    return float(REGISTRY.get_sample_value(_SERIES, {"configured": configured, "effective": effective}) or 0.0)


def test_a_reconfigure_zeroes_the_pair_it_replaced() -> None:
    """Two builds in one process must not leave two series at 1.

    ``prometheus_client`` keeps every label combination it has seen, so without the reset a
    ``== 1`` alert would keep firing on the pair the process no longer serves — the exact
    failure mode an "it degraded once" counter has, reintroduced into the gauge.
    """
    agent_metrics.record_memory_graph_backend(configured="neo4j", effective="in_memory")
    assert _gauge("neo4j", "in_memory") == 1

    agent_metrics.record_memory_graph_backend(configured="in_memory", effective="in_memory")

    assert _gauge("neo4j", "in_memory") == 0, "the replaced pair must not stay at 1"
    assert _gauge("in_memory", "in_memory") == 1
    assert agent_metrics.memory_graph_backend() == ("in_memory", "in_memory")


def test_a_degraded_pair_is_the_only_one_at_one() -> None:
    """Cleared state for the factory tests above; also pins that a real build is not 'degraded'."""
    agent_metrics.record_memory_graph_backend(configured="in_memory", effective="in_memory")
    agent_metrics.record_memory_graph_backend(configured="neo4j", effective="neo4j")

    assert _gauge("neo4j", "neo4j") == 1
    assert _gauge("in_memory", "in_memory") == 0
    assert _gauge("neo4j", "in_memory") == 0
    assert sum(_gauge(c, e) for c in ("in_memory", "neo4j", "unknown") for e in ("in_memory", "neo4j", "unknown")) == 1
