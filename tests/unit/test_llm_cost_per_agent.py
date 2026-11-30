# tests/unit/test_llm_cost_per_agent.py

"""Стоимость называется агентом, а не только ролью (H0 finding P2).

Улика аудита 22.11 (T1): USD был атрибутирован только по роли, потому что
`Harness._record_llm_usage` передавал в метрику `config.role`. Но роль — не агент:
`context_enricher_continuation` и `context_enricher_weaving` делят роль
`context_enricher`, а `attachment_map` числится под ролью `researcher`. Поэтому расход
двух разных агентов складывался в одно число, и вопрос «сколько стоит attachment_map»
не имел ответа.

Граница, которую держит тест: серия токенов/стоимости несёт **и** имя агента, **и**
роль — роль остаётся для старых `sum by (agent)`, имя даёт новый разрез.
"""

from __future__ import annotations

import importlib.util
import sys

from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any

from prometheus_client import REGISTRY

from palatium_ai.core.observability.metrics import agent_metrics

if TYPE_CHECKING:
    import pytest


_AUDIT_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "audit_harness.py"


def _audit() -> ModuleType:
    spec = importlib.util.spec_from_file_location("audit_harness_for_t1", _AUDIT_SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _samples(name: str, **labels: str) -> list[Any]:
    """Counter samples of one family whose labels contain ``labels``."""
    found: list[Any] = []
    for metric in REGISTRY.collect():
        if metric.name != name:
            continue
        for sample in metric.samples:
            if sample.name != f"{name}_total":
                continue
            if all(sample.labels.get(key) == value for key, value in labels.items()):
                found.append(sample)
    return found


def test_the_cost_series_names_the_agent_and_keeps_the_role() -> None:
    agent_metrics.record_token_usage(
        agent_type="context_enricher",
        agent_name="context_enricher_weaving",
        model="tier-small",
        prompt_tokens=11,
        completion_tokens=7,
        cost_usd=0.0125,
    )

    cost = _samples(
        "palatium_llm_cost_usd",
        agent="context_enricher",
        agent_name="context_enricher_weaving",
        model="tier-small",
    )
    tokens = _samples(
        "palatium_llm_tokens",
        agent="context_enricher",
        agent_name="context_enricher_weaving",
        direction="input",
    )

    assert cost, "the cost series must carry agent_name; without it cost is role-only (P2)"
    assert tokens, "the token series must carry agent_name as well"
    assert cost[0].labels["agent_name"] == "context_enricher_weaving"
    assert cost[0].labels["agent"] == "context_enricher"


def test_two_agents_sharing_a_role_do_not_share_a_cost_bucket() -> None:
    """The defect in one assertion: one role, two agents, one number before the fix."""
    agent_metrics.record_token_usage(
        agent_type="context_enricher",
        agent_name="context_enricher_continuation",
        model="tier-small",
        prompt_tokens=1,
        completion_tokens=1,
        cost_usd=0.25,
    )
    agent_metrics.record_token_usage(
        agent_type="context_enricher",
        agent_name="context_enricher_weaving",
        model="tier-small",
        prompt_tokens=1,
        completion_tokens=1,
        cost_usd=0.5,
    )

    continuation = _samples(
        "palatium_llm_cost_usd",
        agent="context_enricher",
        agent_name="context_enricher_continuation",
        model="tier-small",
    )
    weaving = _samples(
        "palatium_llm_cost_usd",
        agent="context_enricher",
        agent_name="context_enricher_weaving",
        model="tier-small",
    )

    assert continuation
    assert weaving
    assert continuation[0].value >= 0.25
    assert weaving[0].value >= 0.5


def _t1_ctx(audit: ModuleType) -> Any:
    metrics = [
        audit.MetricSample(
            name="palatium_llm_cost_usd_total",
            labels={"agent": "context_enricher", "agent_name": "context_enricher_weaving", "model": "tier-small"},
            value=0.75,
        ),
        audit.MetricSample(
            name="palatium_llm_cost_usd_total",
            labels={"agent": "context_enricher", "agent_name": "context_enricher_continuation", "model": "tier-small"},
            value=0.25,
        ),
    ]
    return audit.Ctx(
        events=[],
        lines=[],
        collected_at="2026-11-22T00:00:00+00:00",
        log_source=audit.Source("file", "ok", "test"),
        metrics=metrics,
        metrics_source=audit.Source("metrics", "ok", "test"),
        redis={},
        redis_source=audit.Source("redis", "source_unavailable", "test"),
        pg={},
        pg_source=audit.Source("postgres", "source_unavailable", "test"),
        day="2026-11-21",
        container_label="fixture.log",
        skipped_lines=0,
    )


def test_t1_reports_cost_per_agent_when_the_label_exists() -> None:
    """The audit table must use the new dimension, not silently keep the role roll-up."""
    audit = _audit()

    table = audit.table_t1(_t1_ctx(audit))

    per_agent = {row["key"]: row["primary"] for row in table.rows if row["unit"] == "USD" and row["level"] == "agent"}
    assert per_agent["context_enricher_weaving"] == 0.75
    assert per_agent["context_enricher_continuation"] == 0.25


def test_the_harness_passes_the_agent_name_to_the_metric(monkeypatch: pytest.MonkeyPatch) -> None:
    """The label is useless if the one call site keeps sending the role only."""
    from palatium_ai.application.agents.harness import Harness
    from palatium_ai.domain.agents.agent_config import AgentConfig
    from palatium_ai.domain.llm.models import LLMCompletion, LLMUsage

    recorded: list[dict[str, object]] = []
    monkeypatch.setattr(agent_metrics, "record_token_usage", lambda **kwargs: recorded.append(kwargs))
    config = AgentConfig(name="context_enricher_weaving", role="context_enricher", model_tier="small")
    completion = LLMCompletion(
        content="ok",
        model="tier-small",
        usage=LLMUsage(prompt_tokens=3, completion_tokens=4),
        finish_reason="stop",
        cost_usd=0.02,
    )

    Harness()._record_llm_usage(config=config, completion=completion, fallback_model="tier-small")

    assert recorded, "token usage must be recorded at all"
    assert recorded[0]["agent_type"] == "context_enricher"
    assert recorded[0]["agent_name"] == "context_enricher_weaving"
