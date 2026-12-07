# mcp_servers/edms/edms_adapter/tools/_runtime.py

"""Transport factory with test override (ContextVar) for live-path drills."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from mcp_servers.edms.edms_adapter.client.sed_circuit import SED_UPSTREAM_CIRCUIT
from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport
from mcp_servers.edms.edms_adapter.config import EdmsAdapterConfig

_transport_override: ContextVar[EdmsTransport | None] = ContextVar(
    "edms_adapter_transport",
    default=None,
)


def make_transport(cfg: EdmsAdapterConfig) -> EdmsTransport:
    """Return override transport in tests, else a real ``EdmsTransport``."""
    override = _transport_override.get()
    if override is not None:
        return override
    # Sync process circuit thresholds from env-backed config (W7).
    SED_UPSTREAM_CIRCUIT.failures_to_open = cfg.circuit_failures_to_open
    SED_UPSTREAM_CIRCUIT.open_seconds = cfg.circuit_open_seconds
    return EdmsTransport(
        base_url=cfg.base_url or "",
        timeout_seconds=cfg.timeout_seconds,
        circuit=SED_UPSTREAM_CIRCUIT,
        tls_verify=cfg.tls_verify,
    )


@contextmanager
def override_transport(transport: EdmsTransport) -> Iterator[None]:
    """Temporarily force tools to use ``transport`` (does not aclose it)."""
    token = _transport_override.set(transport)
    try:
        yield
    finally:
        _transport_override.reset(token)


def owns_transport() -> bool:
    """True when the tool created the transport and must aclose it."""
    return _transport_override.get() is None
