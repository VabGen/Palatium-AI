# src/palatium_ai/core/config/observability.py

"""
Модуль observability содержит класс ObservabilityConfig.

Наследуется от BaseConfig и содержит настройки мониторинга и телеметрии.
"""

from pydantic import Field, SecretStr

from .base import BaseConfig


class ObservabilityConfig(BaseConfig):
    """Настройки мониторинга и телеметрии."""

    langchain_tracing_v2: bool = Field(default=True, validation_alias="LANGCHAIN_TRACING_V2")
    langchain_api_key: SecretStr | None = Field(default=None, validation_alias="LANGCHAIN_API_KEY")
    langchain_project: str = Field(default="palatium-ai-prod", validation_alias="LANGCHAIN_PROJECT")
    otel_endpoint: str | None = Field(default=None, validation_alias="OTEL_ENDPOINT")
    turn_hop_budget_ms: int = Field(
        default=15_000,
        ge=1000,
        le=120_000,
        validation_alias="TURN_HOP_BUDGET_MS",
    )
    turn_cost_budget_usd: float = Field(
        default=0.0,
        ge=0.0,
        validation_alias="TURN_COST_BUDGET_USD",
        description="Hard per-turn LLM USD cap (0 disables).",
    )
    daily_cost_budget_usd: float = Field(
        default=0.0,
        ge=0.0,
        validation_alias="DAILY_COST_BUDGET_USD",
        description="Hard per-tenant daily LLM USD cap (0 disables).",
    )
    max_quality_revisions: int = Field(
        default=2,
        ge=0,
        le=10,
        validation_alias="MAX_QUALITY_REVISIONS",
        description="HITL quality revise budget per thread (065 MAX_REVISIONS).",
    )
    circuit_failures_to_open: int = Field(
        default=3,
        ge=1,
        le=20,
        validation_alias="CIRCUIT_FAILURES_TO_OPEN",
    )
    circuit_open_seconds: float = Field(
        default=30.0,
        ge=1.0,
        le=3600.0,
        validation_alias="CIRCUIT_OPEN_SECONDS",
    )
    response_cache_enabled: bool = Field(
        default=True,
        validation_alias="RESPONSE_CACHE_ENABLED",
        description="L1 exact-match FormatterTaskResult cache (P0.2).",
    )
    response_cache_ttl_seconds: int = Field(
        default=3_600,
        ge=0,
        le=86_400,
        validation_alias="RESPONSE_CACHE_TTL_SECONDS",
        description="TTL for L1 response cache entries (0 disables writes).",
    )
    adaptive_grounding_enabled: bool = Field(
        default=False,
        validation_alias="ADAPTIVE_GROUNDING_ENABLED",
        description=(
            "Master switch for Adaptive Grounding (two-key with ADAPTIVE_GROUNDING_ROLLOUT_PCT: ON iff enabled and pct>0)."
        ),
    )
    adaptive_grounding_rollout_pct: int = Field(
        default=0,
        ge=0,
        le=100,
        validation_alias="ADAPTIVE_GROUNDING_ROLLOUT_PCT",
        description=(
            "Sticky per-user rollout 0..100. PCT=0 with ENABLED=true is the "
            "rollback path (startup warns: no traffic until PCT>0)."
        ),
    )
    grounding_judge_sample_rate: float = Field(
        default=0.01,
        ge=0.0,
        le=1.0,
        validation_alias="GROUNDING_JUDGE_SAMPLE_RATE",
        description="Sample rate for fire-and-forget hallucination judge on degraded turns.",
    )
    grounding_judge_model: str = Field(
        default="tier-small",
        validation_alias="GROUNDING_JUDGE_MODEL",
        description="Model tier/alias for grounding hallucination judge.",
    )
    otel_capture_raw_query: bool = Field(
        default=False,
        validation_alias="OTEL_CAPTURE_RAW_QUERY",
        description="Dev-only: attach redacted query string to OTel spans. Never on staging/prod.",
    )
    otel_capture_content: bool = Field(
        default=False,
        validation_alias="OTEL_CAPTURE_CONTENT",
        description=(
            "Attach redacted gen_ai.input.messages/gen_ai.output.messages to spans. "
            "Enforced off outside development (020: no transcript text in traces)."
        ),
    )
    llm_prompt_archive_enabled: bool = Field(
        default=False,
        validation_alias="LLM_PROMPT_ARCHIVE_ENABLED",
        description=("Dev-only: log redacted truncated LLM prompts for debug replay. Never enable on staging/prod (020 PII)."),
    )
