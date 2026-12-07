# src/palatium_ai/core/config/settings.py

"""Модуль settings содержит класс Settings, который наследуется от BaseSettings и содержит все настройки приложения."""

from collections.abc import Callable
from functools import lru_cache
from typing import ClassVar, Final, cast
from urllib.parse import urlparse

from pydantic import Field, computed_field, model_validator
from pydantic_settings import SettingsConfigDict

from .answer import AnswerWriterConfig
from .app import DEPLOYED_ENVIRONMENTS, KNOWN_ENVIRONMENTS, AppConfig
from .attachments import AttachmentConfig
from .base import BaseConfig
from .code_execute import CodeExecuteConfig
from .connectors import ConnectorsConfig
from .contextualizer import ContextualizerConfig
from .database import DatabaseConfig, RedisConfig
from .embeddings import EmbeddingConfig
from .formatter import FormatterConfig
from .knowledge import KnowledgeConfig
from .llm import LLMConfig
from .logging import LoggingConfig
from .mcp import MCPConfig
from .memory import MemoryConfig
from .observability import ObservabilityConfig
from .orchestration import OrchestrationConfig
from .project_context import ProjectContextConfig
from .retention import RetentionConfig
from .security import SecurityConfig
from .skills import SkillsConfig
from .web import WebConfig

# Deployed CORS / Origin hosts that look like templates or lab loopbacks (I1.1).
# Match exact host or DNS suffix (leading dot), never bare substring.
_CORS_PLACEHOLDER_HOSTS: Final[frozenset[str]] = frozenset(
    {
        "example.com",
        "example.org",
        "localhost",
        "127.0.0.1",
        "0.0.0.0",  # noqa: S104 — CORS denylist entry, not a bind address
        "::1",
    }
)
_CORS_PLACEHOLDER_SUFFIXES: Final[tuple[str, ...]] = (
    ".example.com",
    ".example.org",
    ".localhost",
    ".local",
    ".test",
)


def origin_hostname(url: str) -> str | None:
    """Hostname from an Origin/URL string; None when unparseable. Casefolded, no port."""
    text = url.strip()
    if not text:
        return None
    parsed = urlparse(text if "://" in text else f"https://{text}")
    host = parsed.hostname
    if host is None or not host.strip():
        return None
    return host.casefold()


def is_cors_placeholder_host(host: str) -> bool:
    """True for lab/template hosts (suffix-safe; ``myexample.com`` is not a hit)."""
    normalized = host.casefold().strip(".")
    if normalized in _CORS_PLACEHOLDER_HOSTS:
        return True
    return any(normalized == suffix.lstrip(".") or normalized.endswith(suffix) for suffix in _CORS_PLACEHOLDER_SUFFIXES)


def _refuse_deployed_cors(origins: tuple[str, ...]) -> None:
    if not origins:
        raise ValueError("CORS_ORIGINS must list at least one origin when ENVIRONMENT is staging or production")
    for origin in origins:
        if origin == "*" or "*" in origin:
            raise ValueError("CORS_ORIGINS must not contain wildcards (*) when ENVIRONMENT is staging or production")
        host = origin_hostname(origin)
        if host is None or is_cors_placeholder_host(host):
            raise ValueError(
                "CORS_ORIGINS must not use placeholder/lab hosts "
                "(example.com, localhost, .local, .test, …) when ENVIRONMENT is staging or production"
            )


def _refuse_deployed_edms_base_url(*, base_url: str | None, exchange_origins: tuple[str, ...]) -> None:
    base = (base_url or "").strip()
    if not base:
        raise ValueError("EDMS_BASE_URL must be set when ENVIRONMENT is staging or production and source=store")
    parsed_base = urlparse(base)
    if parsed_base.scheme.casefold() != "https":
        raise ValueError("EDMS_BASE_URL must use https when ENVIRONMENT is staging or production")
    # Origin-only: credentials / path / query must not ship in env (leak risk in logs).
    if parsed_base.username is not None or parsed_base.password is not None:
        raise ValueError("EDMS_BASE_URL must not include userinfo when ENVIRONMENT is staging or production")
    path = parsed_base.path or ""
    if path not in ("", "/"):
        raise ValueError("EDMS_BASE_URL must not include a path when ENVIRONMENT is staging or production")
    if parsed_base.query:
        raise ValueError("EDMS_BASE_URL must not include a query when ENVIRONMENT is staging or production")
    if parsed_base.fragment:
        raise ValueError("EDMS_BASE_URL must not include a fragment when ENVIRONMENT is staging or production")
    base_host = origin_hostname(base)
    if base_host is None:
        raise ValueError("EDMS_BASE_URL must include a hostname when ENVIRONMENT is staging or production")
    origin_hosts = {origin_hostname(item) for item in exchange_origins}
    origin_hosts.discard(None)
    if base_host in origin_hosts:
        raise ValueError(
            "EDMS_BASE_URL host must not match any EDMS_EXCHANGE_ORIGINS host "
            "(API origin vs SPA Origin) when ENVIRONMENT is staging or production"
        )


def _load_database_config() -> DatabaseConfig:
    """BaseSettings читает POSTGRES_* без аргументов; stubs требуют user/password/db."""
    load = cast("Callable[[], DatabaseConfig]", DatabaseConfig)
    return load()


class Settings(BaseConfig):
    """Агрегатор всех конфигураций. Использует default_factory для инстанцирования суб-конфигов."""

    app: AppConfig = Field(default_factory=AppConfig)
    db: DatabaseConfig = Field(default_factory=_load_database_config)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    redis: RedisConfig = Field(default_factory=RedisConfig)
    security: SecurityConfig = Field(default_factory=SecurityConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    embeddings: EmbeddingConfig = Field(default_factory=EmbeddingConfig)
    knowledge: KnowledgeConfig = Field(default_factory=KnowledgeConfig)
    mcp: MCPConfig = Field(default_factory=MCPConfig)
    connectors: ConnectorsConfig = Field(default_factory=ConnectorsConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    skills: SkillsConfig = Field(default_factory=SkillsConfig)
    project_context: ProjectContextConfig = Field(default_factory=ProjectContextConfig)
    observability: ObservabilityConfig = Field(default_factory=ObservabilityConfig)
    orchestration: OrchestrationConfig = Field(default_factory=OrchestrationConfig)
    retention: RetentionConfig = Field(default_factory=RetentionConfig)
    web: WebConfig = Field(default_factory=WebConfig)
    attachments: AttachmentConfig = Field(default_factory=AttachmentConfig)
    code_execute: CodeExecuteConfig = Field(default_factory=CodeExecuteConfig)
    formatter: FormatterConfig = Field(default_factory=FormatterConfig)
    answer: AnswerWriterConfig = Field(default_factory=AnswerWriterConfig)
    contextualizer: ContextualizerConfig = Field(default_factory=ContextualizerConfig)

    model_config: ClassVar[SettingsConfigDict] = SettingsConfigDict(frozen=True)

    @model_validator(mode="after")
    def _deployed_environment_refuses_memory_that_cannot_erase(self) -> Settings:
        """Staging/production must not run a memory backend (or CE stub) that cannot delete.

        This is the only object that sees ``app.environment`` and ``memory.*`` at once,
        and ``core`` may not import ``domain`` (rule 000), so the cross-config check lives
        here. Fail-closed by construction: a deployed environment with a hosted backend
        wired (``mem0``/``graphiti`` adapters return ``False`` from ``forget`` and ``0``
        from ``clear_namespace``) would let a user's "forget"/"clear all" card succeed
        while nothing is erased. ``/ready`` only *warns* about that, so the refusal has to
        happen before the process serves a turn.

        No new env key: the gate reads existing ``MEMORY_BACKEND`` and
        ``MEMORY_CROSS_ENCODER_RERANK``. Development keeps both for experiments.
        """
        if self.app.environment not in DEPLOYED_ENVIRONMENTS:
            return self
        if self.memory.backend != "postgres":
            msg = (
                "MEMORY_BACKEND must be 'postgres' in staging/production: "
                f"{self.memory.backend!r} cannot erase (forget/clear are no-ops), "
                "so the user's deletion cards would report success while erasing nothing"
            )
            raise ValueError(msg)
        if self.memory.cross_encoder_rerank:
            msg = (
                "MEMORY_CROSS_ENCODER_RERANK must be false in staging/production: "
                "the only wired provider is TokenOverlapCrossEncoder, a lexical stub, "
                "so the flag would silently mean 'stub on'"
            )
            raise ValueError(msg)
        return self

    @model_validator(mode="after")
    def _edms_embed_auth_fail_closed(self) -> Settings:
        """ADR 0031 / I1+I1.1: deployed embed auth fail-closed (store, Origins, BASE_URL, CORS).

        Refuses smoke/inbound SED bearer sources, contradictory forward flag, a
        non-empty ``EDMS_USER_BEARER`` smoke secret, empty/placeholder CORS, and an
        empty or SPA-colliding ``EDMS_BASE_URL`` when ``source=store``. Messages
        never include secret values. Trusted-proxy is out of scope until IP echo.
        """
        env = self.app.environment
        if env not in KNOWN_ENVIRONMENTS:
            raise ValueError("ENVIRONMENT must be one of development|staging|production")
        if env not in DEPLOYED_ENVIRONMENTS:
            return self
        source = self.mcp.resolve_sed_bearer_source()
        if source != "store":
            raise ValueError("EDMS_SED_BEARER_SOURCE must be 'store' when ENVIRONMENT is staging or production")
        # inbound forward is lab-only; also refuse contradictory true+non-inbound pairs.
        if self.mcp.edms_forward_inbound_bearer:
            raise ValueError("EDMS_FORWARD_INBOUND_BEARER must be false when ENVIRONMENT is staging or production")
        smoke = self.mcp.edms_user_bearer
        if smoke is not None and smoke.get_secret_value().strip():
            raise ValueError(
                "EDMS_USER_BEARER must be empty when ENVIRONMENT is staging or production (smoke bearer is lab-only)"
            )
        if not self.mcp.edms_exchange_origin_list:
            raise ValueError("EDMS_EXCHANGE_ORIGINS must list at least one Origin when ENVIRONMENT is staging or production")
        cap = self.mcp.edms_sed_bearer_ttl_cap
        if cap <= 0 or cap > 3600:
            raise ValueError("EDMS_SED_BEARER_TTL_CAP must be in 1..3600 when ENVIRONMENT is staging or production")
        _refuse_deployed_cors(self.security.cors_origin_list)
        # store mode talks to Канцлер; empty base ⇒ silent stub — refuse in deployed.
        _refuse_deployed_edms_base_url(
            base_url=self.mcp.edms_base_url,
            exchange_origins=self.mcp.edms_exchange_origin_list,
        )
        return self

    @computed_field  # type: ignore[prop-decorator]  # pydantic plugin gap (017)
    @property
    def postgres_checkpointer_enabled(self) -> bool:
        """Durable AsyncPostgresSaver: explicit flag, else on for staging/production."""
        flag = self.memory.use_postgres_checkpointer
        if flag is not None:
            return flag
        return self.app.environment in ("staging", "production")

    def mcp_jwt_signing_secret(self) -> str | None:
        """Secret for minting MCP JWTs: MCP_JWT_SECRET, else HS* JWT_SECRET."""
        dedicated = self.mcp.configured_jwt_secret()
        if dedicated is not None:
            return dedicated
        if self.security.jwt_secret is None:
            return None
        if not self.security.jwt_algorithm.startswith("HS"):
            return None
        text = self.security.jwt_secret.get_secret_value().strip()
        return text or None


@lru_cache
def get_settings() -> Settings:
    """Провайдер настроек для FastAPI Depends."""
    return Settings()
