# src/palatium_ai/core/config/mcp.py

"""Модуль MCP (Model Context Protocol) содержит класс MCPConfig."""

from __future__ import annotations

import json

from typing import Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import NoDecode

from .base import BaseConfig


def _parse_json_object(value: object, *, env_name: str) -> dict[str, object]:
    """Parse dict env: accept dict, JSON object string, or empty → {}."""
    if value is None or value == "":
        return {}
    if isinstance(value, dict):
        return {str(k): v for k, v in value.items()}
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return {}
        raw: object = json.loads(text)
        if not isinstance(raw, dict):
            raise TypeError(f"{env_name} must be a JSON object")
        return {str(k): v for k, v in raw.items()}
    raise TypeError(f"{env_name} must be a JSON object")


class MCPConfig(BaseConfig):
    """Конфигурация MCP-серверов."""

    enabled: bool = Field(default=True, validation_alias="MCP_ENABLED")
    # NoDecode: pydantic-settings JSON-decodes dict envs before validators;
    # MCP_SERVERS="" / MCP_SERVER_AUTH_TOKENS="" would crash entrypoint.
    servers: Annotated[dict[str, str], NoDecode] = Field(
        default_factory=dict,
        validation_alias="MCP_SERVERS",
    )
    servers_file: str | None = Field(default=None, validation_alias="MCP_SERVERS_FILE")
    timeout_seconds: int = Field(default=30, validation_alias="MCP_TIMEOUT_SECONDS")
    # Per-tool overrides (070): keys are "server.tool" (most specific), bare "tool",
    # or "default". Miss → timeout_seconds. Every value MUST stay below the calling
    # AgentConfig.timeout_seconds (enforced at startup, see bootstrap wiring).
    tool_timeouts: Annotated[dict[str, int], NoDecode] = Field(
        default_factory=dict,
        validation_alias="MCP_TOOL_TIMEOUT_SECONDS",
    )
    retry_attempts: int = Field(default=3, validation_alias="MCP_RETRY_ATTEMPTS")
    retry_delay: float = Field(default=1.0, validation_alias="MCP_RETRY_DELAY")
    consul_watch_interval: int = Field(default=60, validation_alias="MCP_CONSUL_WATCH_INTERVAL")

    # Shared opaque Bearer (legacy local / emergency). Prefer MCP_JWT_SECRET (Phase 3).
    auth_token: SecretStr | None = Field(default=None, validation_alias="MCP_AUTH_TOKEN")
    # Optional per-server opaque overrides: {"edms":"token-a","analytics":"token-b"}
    server_auth_tokens: Annotated[dict[str, SecretStr], NoDecode] = Field(
        default_factory=dict,
        validation_alias="MCP_SERVER_AUTH_TOKENS",
    )
    # HS* secret to mint aud=mcp:<server> JWTs (falls back to JWT_SECRET via Settings).
    jwt_secret: SecretStr | None = Field(default=None, validation_alias="MCP_JWT_SECRET")
    jwt_issuer: str = Field(default="palatium-mcp", validation_alias="MCP_JWT_ISSUER")
    jwt_algorithm: str = Field(default="HS256", validation_alias="MCP_JWT_ALGORITHM")
    jwt_ttl_seconds: int = Field(default=300, ge=60, le=3600, validation_alias="MCP_JWT_TTL_SECONDS")
    # When true, startup fails if neither JWT signing material nor static tokens cover servers.
    auth_required: bool = Field(default=False, validation_alias="MCP_AUTH_REQUIRED")
    # Allow http://127.0.0.1|localhost for local stubs (disable in locked-down envs).
    allow_http_loopback: bool = Field(default=True, validation_alias="MCP_ALLOW_HTTP_LOOPBACK")
    # Extra hosts permitted for http:// (Compose DNS names). Comma-separated.
    http_allowed_hosts: str = Field(
        default="localhost,127.0.0.1,::1,mcp-edms,mcp-analytics,mcp-platform",
        validation_alias="MCP_HTTP_ALLOWED_HOSTS",
    )
    # Legacy bool (ADR 0031): true≈inbound Palatium JWT as SED bearer (broken for
    # Канцлер HS256). Prefer EDMS_SED_BEARER_SOURCE. When SOURCE unset, false→smoke.
    edms_forward_inbound_bearer: bool = Field(
        default=False,
        validation_alias="EDMS_FORWARD_INBOUND_BEARER",
    )
    # store = Redis SED bearer from /api/auth/edms-exchange; smoke = EDMS_USER_BEARER;
    # inbound = legacy forward of Palatium JWT (lab only / tests).
    edms_sed_bearer_source: str = Field(
        default="smoke",
        validation_alias="EDMS_SED_BEARER_SOURCE",
    )
    # Host-side Канцлер API origin for exchange (same key as mcp-edms adapter).
    edms_base_url: str | None = Field(default=None, validation_alias="EDMS_BASE_URL")
    edms_tls_verify: bool = Field(default=True, validation_alias="EDMS_TLS_VERIFY")
    edms_user_bearer: SecretStr | None = Field(
        default=None,
        validation_alias="EDMS_USER_BEARER",
    )
    edms_exchange_ttl_seconds: int = Field(
        default=1800,
        ge=60,
        le=86_400,
        validation_alias="EDMS_EXCHANGE_TTL_SECONDS",
        description=(
            "Upper bound for the minted Palatium JWT; the actual TTL is "
            "min(this, SED bearer binding TTL) so the widget's 401 refresh always "
            "rebinds the SED token before it disappears from the store."
        ),
    )
    # Exact Origin allow-list for POST /api/auth/edms-exchange (CSV). Empty OK at
    # boot only in development (gate still 403); staging/production refuse empty.
    edms_exchange_origins: str = Field(
        default="",
        validation_alias="EDMS_EXCHANGE_ORIGINS",
        description="Comma-separated Origins (scheme+host+port). No wildcards.",
    )
    # Dedicated exchange budget (own RateLimitMiddleware bucket; not shared with API_*).
    edms_exchange_rate_limit: int = Field(
        default=10,
        ge=1,
        le=1000,
        validation_alias="EDMS_EXCHANGE_RATE_LIMIT",
    )
    edms_exchange_rate_limit_window_seconds: int = Field(
        default=60,
        ge=1,
        le=3600,
        validation_alias="EDMS_EXCHANGE_RATE_LIMIT_WINDOW_SECONDS",
    )
    # Per-subject exchange mint budget (after me; SED call already done — IP limit protects SED).
    edms_exchange_subject_rate_limit: int = Field(
        default=10,
        ge=1,
        le=1000,
        validation_alias="EDMS_EXCHANGE_SUBJECT_RATE_LIMIT",
    )
    edms_exchange_subject_rate_limit_window_seconds: int = Field(
        default=60,
        ge=1,
        le=3600,
        validation_alias="EDMS_EXCHANGE_SUBJECT_RATE_LIMIT_WINDOW_SECONDS",
    )
    # Cap for Redis SED bearer TTL (min with Канцлер exp - now).
    # Deployed Environments additionally require 1..3600 via Settings fail-closed.
    edms_sed_bearer_ttl_cap: int = Field(
        default=900,
        ge=0,
        le=86_400,
        validation_alias="EDMS_SED_BEARER_TTL_CAP",
    )

    consul_url: str | None = Field(default=None, validation_alias="MCP_CONSUL_URL")
    consul_token: SecretStr | None = Field(default=None, validation_alias="MCP_CONSUL_TOKEN")
    consul_datacenter: str | None = Field(default=None, validation_alias="MCP_CONSUL_DATACENTER")
    consul_prefix: str = Field(default="mcp/", validation_alias="MCP_CONSUL_PREFIX")

    @field_validator(
        "auth_token",
        "consul_token",
        "servers_file",
        "jwt_secret",
        "edms_user_bearer",
        "edms_base_url",
        mode="before",
    )
    @classmethod
    def _empty_auth_token_as_none(cls, value: object) -> object:
        if value is None or value == "":
            return None
        return value

    @field_validator("edms_sed_bearer_source")
    @classmethod
    def _sed_bearer_source(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if cleaned not in {"store", "smoke", "inbound"}:
            raise ValueError("EDMS_SED_BEARER_SOURCE must be store|smoke|inbound")
        return cleaned

    @field_validator("edms_exchange_origins")
    @classmethod
    def _forbid_exchange_origin_wildcards(cls, value: str) -> str:
        for origin in (part.strip() for part in value.split(",")):
            if not origin:
                continue
            if origin == "*" or "*" in origin:
                raise ValueError("EDMS_EXCHANGE_ORIGINS must not contain wildcards (*)")
        return value

    def resolve_sed_bearer_source(self) -> str:
        """Effective SED bearer source (ADR 0031)."""
        return self.edms_sed_bearer_source

    @property
    def edms_exchange_origin_list(self) -> tuple[str, ...]:
        """Parsed exact Origins for edms-exchange (empty → Origin middleware 403)."""
        return tuple(origin.strip() for origin in self.edms_exchange_origins.split(",") if origin.strip())

    @field_validator("jwt_issuer", mode="before")
    @classmethod
    def _empty_jwt_issuer_as_default(cls, value: object) -> str:
        if value is None or (isinstance(value, str) and not value.strip()):
            return "palatium-mcp"
        return str(value).strip()

    @field_validator("jwt_algorithm")
    @classmethod
    def _jwt_algorithm_hs_only(cls, value: str) -> str:
        algo = value.strip()
        if not algo.startswith("HS"):
            raise ValueError("MCP_JWT_ALGORITHM must be HS* in Phase 3 (use JWKS later for RS*)")
        return algo

    @field_validator("servers", mode="before")
    @classmethod
    def _parse_servers(cls, value: object) -> dict[str, str]:
        raw = _parse_json_object(value, env_name="MCP_SERVERS")
        return {k.strip(): str(v).strip() for k, v in raw.items() if str(k).strip() and str(v).strip()}

    @field_validator("tool_timeouts", mode="before")
    @classmethod
    def _parse_tool_timeouts(cls, value: object) -> dict[str, int]:
        """Accept JSON env string / dict; coerce positive integer seconds."""
        raw = _parse_json_object(value, env_name="MCP_TOOL_TIMEOUT_SECONDS")
        out: dict[str, int] = {}
        for key, seconds in raw.items():
            name = str(key).strip()
            if not name:
                continue
            try:
                parsed = int(str(seconds).strip())
            except ValueError as exc:
                raise ValueError(f"MCP_TOOL_TIMEOUT_SECONDS[{name}] must be an integer") from exc
            if parsed <= 0:
                raise ValueError(f"MCP_TOOL_TIMEOUT_SECONDS[{name}] must be > 0")
            out[name] = parsed
        return out

    @field_validator("server_auth_tokens", mode="before")
    @classmethod
    def _parse_server_auth_tokens(cls, value: object) -> dict[str, SecretStr]:
        """Accept JSON env string or dict; wrap values as SecretStr."""
        raw = _parse_json_object(value, env_name="MCP_SERVER_AUTH_TOKENS")
        out: dict[str, SecretStr] = {}
        for key, token in raw.items():
            name = str(key).strip()
            if not name:
                continue
            if isinstance(token, SecretStr):
                out[name] = token
            else:
                text = str(token).strip()
                if text:
                    out[name] = SecretStr(text)
        return out

    def resolve_static_token(self, server_name: str) -> str | None:
        """Opaque Bearer only (no JWT mint)."""
        override = self.server_auth_tokens.get(server_name)
        if override is not None:
            text = override.get_secret_value().strip()
            if text:
                return text
        if self.auth_token is None:
            return None
        return self.auth_token.get_secret_value()

    def resolve_auth_token(self, server_name: str) -> str | None:
        """Backward-compatible alias: opaque static token only.

        Prefer the infrastructure resolver (``resolve_settings_bearer``) for JWT.
        """
        return self.resolve_static_token(server_name)

    def resolve_tool_timeout(self, server_name: str, tool_name: str) -> int:
        """Per-tool timeout seconds (070); most specific key wins, else MCP_TIMEOUT_SECONDS."""
        for key in (f"{server_name}.{tool_name}", tool_name, "default"):
            override = self.tool_timeouts.get(key)
            if override is not None:
                return override
        return self.timeout_seconds

    def configured_jwt_secret(self) -> str | None:
        """Return MCP_JWT_SECRET when set."""
        if self.jwt_secret is None:
            return None
        text = self.jwt_secret.get_secret_value().strip()
        return text or None

    def http_host_allowlist(self) -> frozenset[str]:
        """Hosts allowed to use http:// (never https bypass)."""
        return frozenset(part.strip().lower() for part in self.http_allowed_hosts.split(",") if part.strip())
