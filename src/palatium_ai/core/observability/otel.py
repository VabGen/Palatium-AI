# src/palatium_ai/core/observability/otel.py

"""OpenTelemetry bootstrap (040) — primary tracing; LangSmith secondary via env."""

from __future__ import annotations

from typing import TYPE_CHECKING

import structlog

if TYPE_CHECKING:
    from opentelemetry.trace import Tracer

    from palatium_ai.core.config.observability import ObservabilityConfig

logger = structlog.get_logger(__name__)

_TRACER: Tracer | None = None
_OTEL_ENABLED = False


def setup_otel_tracing(observability: ObservabilityConfig, *, service_name: str) -> bool:
    """Configure OTel TracerProvider when OTEL_ENDPOINT is set. Returns True if enabled."""
    global _TRACER, _OTEL_ENABLED

    endpoint = (observability.otel_endpoint or "").strip()
    if not endpoint:
        logger.info("otel.tracing.disabled", reason="OTEL_ENDPOINT unset")
        _OTEL_ENABLED = False
        _TRACER = None
        return False

    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:  # pragma: no cover
        logger.warning("otel.tracing.disabled", reason="opentelemetry packages not installed")
        _OTEL_ENABLED = False
        _TRACER = None
        return False

    resource = Resource.create({"service.name": service_name})
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=endpoint)
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    _TRACER = trace.get_tracer("palatium_ai")
    _OTEL_ENABLED = True
    logger.info("otel.tracing.enabled", endpoint=endpoint, service=service_name)
    return True


def get_tracer() -> Tracer | None:
    """Return OTel tracer when bootstrap succeeded."""
    return _TRACER


_TRACES_PATH = "/v1/traces"
_METRICS_PATH = "/v1/metrics"


def derive_metrics_endpoint(traces_endpoint: str) -> str | None:
    """OTLP/HTTP metrics URL from the configured traces URL (``…/v1/traces``).

    ``OTEL_ENDPOINT`` is documented as the full traces URL, so the sibling signal URL is
    a suffix swap, not a guess. Anything else returns ``None``: appending ``/v1/metrics``
    to an unknown path would export to a URL the operator never configured (040).
    """
    trimmed = (traces_endpoint or "").strip().rstrip("/")
    if not trimmed.endswith(_TRACES_PATH):
        return None
    return trimmed[: -len(_TRACES_PATH)] + _METRICS_PATH


def setup_otel_metrics(observability: ObservabilityConfig, *, service_name: str) -> bool:
    """Configure OTLP/HTTP metric export for ``gen_ai.client.*`` histograms (SPEC-006 §5).

    Metrics live next to traces in the same collector: a histogram with no reader is a
    number nobody can query, and inventing a second backend would be a new dependency.
    """
    endpoint = (observability.otel_endpoint or "").strip()
    if not endpoint:
        logger.info("otel.metrics.disabled", reason="OTEL_ENDPOINT unset")
        return False
    metrics_endpoint = derive_metrics_endpoint(endpoint)
    if metrics_endpoint is None:
        logger.info(
            "otel.metrics.disabled",
            reason="OTEL_ENDPOINT is not an OTLP/HTTP traces URL",
            endpoint=endpoint,
        )
        return False
    try:
        from opentelemetry import metrics
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
        from opentelemetry.sdk.resources import Resource
    except ImportError:  # pragma: no cover
        logger.warning("otel.metrics.disabled", reason="opentelemetry metrics exporter not installed")
        return False

    reader = PeriodicExportingMetricReader(OTLPMetricExporter(endpoint=metrics_endpoint))
    provider = MeterProvider(
        resource=Resource.create({"service.name": service_name}),
        metric_readers=[reader],
    )
    metrics.set_meter_provider(provider)
    logger.info("otel.metrics.enabled", endpoint=metrics_endpoint, service=service_name)
    return True


def otel_tracing_enabled() -> bool:
    return _OTEL_ENABLED
