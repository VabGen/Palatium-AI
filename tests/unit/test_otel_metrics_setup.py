# tests/unit/test_otel_metrics_setup.py

"""SPEC-006 §5: `gen_ai.client.*` получают экспортёр только на измеренном URL.

Гистограмма без ридера — число, которое никто не может запросить; поэтому bootstrap
обязан либо включить OTLP/HTTP-экспорт на sibling-URL трейсов, либо честно сказать
`otel.metrics.disabled`. Угадывать URL коллектора нельзя (040), а «тихо включить на
неизвестный путь» — это отправка телеметрии туда, что оператор не настраивал.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

import palatium_ai.core.observability.otel as otel_module

if TYPE_CHECKING:
    import pytest


def _config(endpoint: str) -> SimpleNamespace:
    """Minimal stand-in: `setup_otel_metrics` reads only `otel_endpoint`."""
    return SimpleNamespace(otel_endpoint=endpoint)


def test_metrics_are_disabled_without_an_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[object] = []
    monkeypatch.setattr("opentelemetry.metrics.set_meter_provider", called.append)

    assert otel_module.setup_otel_metrics(_config(""), service_name="palatium") is False
    assert called == []


def test_metrics_are_disabled_for_an_unrecognised_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    """Appending `/v1/metrics` to an unknown path would export where nobody listens."""
    called: list[object] = []
    monkeypatch.setattr("opentelemetry.metrics.set_meter_provider", called.append)

    assert otel_module.setup_otel_metrics(_config("http://otel:4318"), service_name="palatium") is False
    assert called == []


def test_metrics_use_the_traces_sibling_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    exported: list[str] = []
    registered: list[object] = []

    class _Exporter:
        def __init__(self, *, endpoint: str) -> None:
            exported.append(endpoint)

    class _Reader:
        def __init__(self, exporter: object) -> None:
            self.exporter = exporter

    class _Provider:
        def __init__(self, *, resource: object, metric_readers: list[object]) -> None:
            self.resource = resource
            self.metric_readers = metric_readers

    monkeypatch.setattr("opentelemetry.exporter.otlp.proto.http.metric_exporter.OTLPMetricExporter", _Exporter)
    monkeypatch.setattr("opentelemetry.sdk.metrics.export.PeriodicExportingMetricReader", _Reader)
    monkeypatch.setattr("opentelemetry.sdk.metrics.MeterProvider", _Provider)
    monkeypatch.setattr("opentelemetry.metrics.set_meter_provider", registered.append)

    enabled = otel_module.setup_otel_metrics(
        _config("http://otel:4318/v1/traces"),
        service_name="palatium",
    )

    assert enabled is True
    assert exported == ["http://otel:4318/v1/metrics"]
    assert len(registered) == 1
