# mcp_servers/edms/edms_adapter/config.py

"""Fail-closed adapter config. Empty ``EDMS_BASE_URL`` ⇒ stub mode (no SED HTTP)."""

from __future__ import annotations

import os

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class EdmsAdapterConfig:
    """Runtime knobs for the EDMS MCP adapter."""

    base_url: str | None
    timeout_seconds: float
    max_hits: int
    title_max_chars: int
    circuit_failures_to_open: int
    circuit_open_seconds: float
    tls_verify: bool

    @property
    def live(self) -> bool:
        """True when a Канцлер base URL is configured."""
        return bool(self.base_url)


def _positive_float(name: str, raw: str, *, default: float) -> float:
    text = raw.strip() or str(default)
    try:
        value = float(text)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a positive number") from exc
    if value <= 0:
        raise RuntimeError(f"{name} must be > 0")
    return value


def _positive_int(name: str, raw: str, *, default: int) -> int:
    text = raw.strip() or str(default)
    try:
        value = int(text)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a positive integer") from exc
    if value <= 0:
        raise RuntimeError(f"{name} must be > 0")
    return value


def _env_bool(name: str, raw: str, *, default: bool) -> bool:
    text = raw.strip().lower()
    if not text:
        return default
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    raise RuntimeError(f"{name} must be a boolean (true/false)")


def load_config() -> EdmsAdapterConfig:
    """Load from env. No default localhost SED port (junior antipattern)."""
    raw_url = os.environ.get("EDMS_BASE_URL", "").strip().rstrip("/")
    return EdmsAdapterConfig(
        base_url=raw_url or None,
        timeout_seconds=_positive_float(
            "EDMS_HTTP_TIMEOUT_SECONDS",
            os.environ.get("EDMS_HTTP_TIMEOUT_SECONDS", "30"),
            default=30.0,
        ),
        max_hits=5,
        title_max_chars=_positive_int(
            "EDMS_TITLE_MAX_CHARS",
            os.environ.get("EDMS_TITLE_MAX_CHARS", "160"),
            default=160,
        ),
        circuit_failures_to_open=_positive_int(
            "EDMS_CIRCUIT_FAILURES",
            os.environ.get("EDMS_CIRCUIT_FAILURES", "3"),
            default=3,
        ),
        circuit_open_seconds=_positive_float(
            "EDMS_CIRCUIT_OPEN_SECONDS",
            os.environ.get("EDMS_CIRCUIT_OPEN_SECONDS", "30"),
            default=30.0,
        ),
        # Default True (fail-closed). Lab self-signed Канцлер: EDMS_TLS_VERIFY=false.
        tls_verify=_env_bool(
            "EDMS_TLS_VERIFY",
            os.environ.get("EDMS_TLS_VERIFY", "true"),
            default=True,
        ),
    )
