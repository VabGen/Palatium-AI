# src/palatium_ai/application/agents/evals/hardening/suites.py

"""What the live baseline measures and what one run will cost (MASTER_PLAN §9.3–§9.7).

The suite table is deliberately explicit: which test file, which prompt file it exercises,
how many provider calls one case makes, through which adapter slot, and how many retries
the agent config allows. Those numbers are assumptions, not measurements — they are
written into ``meta.json`` next to the plan so a reader can recompute the ceiling instead
of trusting it.

Three adapter slots exist because a test can obtain a port in three ways:

* ``generator`` — a factory client for the configured generator provider;
* ``judge`` — a factory client for the independent judge provider;
* ``direct`` — a ``LiteLLMAdapter`` built by the test itself (the Formatter smoke).

Pricing all three separately is what keeps the ceiling honest.
"""

from __future__ import annotations

import math

from dataclasses import dataclass
from typing import TYPE_CHECKING

from palatium_ai.application.agents.evals.hardening.pricing import (
    ModelPrice,
    estimate_tokens,
    format_usd,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

#: Judge-call assumptions for the liveness suite (rubric + answer in, verdict out).
JUDGE_INPUT_TOKENS = 1_200
JUDGE_OUTPUT_TOKENS = 200


@dataclass(frozen=True, slots=True)
class SuiteNode:
    """One pytest node (file + optional ``-k``) inside a named suite."""

    path: str
    keyword: str | None
    #: Calls per case through the factory generator client.
    calls_per_case: int
    #: Absolute call count for the worst path (repair loops).
    max_calls_per_case: int
    #: Calls per case through a test-built ``LiteLLMAdapter``.
    direct_calls_per_case: int
    max_direct_calls_per_case: int
    judge_calls_per_case: int
    input_overhead_tokens: int
    output_tokens: int
    max_retries: int

    def node_id(self) -> str:
        return f"{self.path}::{self.keyword}" if self.keyword else self.path


@dataclass(frozen=True, slots=True)
class BaselineSuite:
    """A measured prompt surface: one prompt file, one or more pytest nodes."""

    suite_id: str
    prompt_path: str
    prompt_names: tuple[str, ...]
    nodes: tuple[SuiteNode, ...]


BASELINE_SUITES: tuple[BaselineSuite, ...] = (
    BaselineSuite(
        suite_id="intent_classifier",
        prompt_path="src/palatium_ai/application/agents/intent_classifier/prompts.py",
        prompt_names=("INTENT_CLASSIFIER_SYSTEM_PROMPT",),
        nodes=(
            SuiteNode(
                path="tests/eval/test_voice_addressing_live.py",
                keyword=None,
                calls_per_case=1,
                max_calls_per_case=1,
                direct_calls_per_case=0,
                max_direct_calls_per_case=0,
                judge_calls_per_case=0,
                input_overhead_tokens=300,
                output_tokens=400,
                max_retries=1,
            ),
        ),
    ),
    BaselineSuite(
        suite_id="contextualizer",
        prompt_path="src/palatium_ai/application/agents/context_enricher/continuation/prompts.py",
        prompt_names=("CONTEXTUALIZER_SYSTEM_PROMPT",),
        nodes=(
            SuiteNode(
                path="tests/eval/test_memory_spine_live.py",
                keyword="not memory_keeper",
                calls_per_case=1,
                max_calls_per_case=1,
                direct_calls_per_case=0,
                max_direct_calls_per_case=0,
                judge_calls_per_case=0,
                input_overhead_tokens=900,
                output_tokens=400,
                max_retries=2,
            ),
        ),
    ),
    BaselineSuite(
        suite_id="memory_keeper",
        prompt_path="src/palatium_ai/application/agents/memory_keeper/prompts.py",
        prompt_names=("MEMORY_KEEPER_SYSTEM_PROMPT",),
        nodes=(
            SuiteNode(
                path="tests/eval/test_memory_spine_live.py",
                keyword="memory_keeper",
                calls_per_case=1,
                max_calls_per_case=1,
                direct_calls_per_case=0,
                max_direct_calls_per_case=0,
                judge_calls_per_case=0,
                input_overhead_tokens=700,
                output_tokens=600,
                max_retries=2,
            ),
        ),
    ),
    BaselineSuite(
        suite_id="formatter",
        prompt_path="src/palatium_ai/application/agents/formatter/prompts.py",
        prompt_names=("FORMATTER_SYSTEM_PROMPT", "FORMATTER_SCHEMA_PROMPT"),
        nodes=(
            SuiteNode(
                # The smoke builds its own qwen adapter, hence the ``direct`` slot.
                path="tests/live/test_formatter_structured_smoke.py",
                keyword=None,
                calls_per_case=0,
                max_calls_per_case=0,
                direct_calls_per_case=1,
                max_direct_calls_per_case=2,
                judge_calls_per_case=0,
                input_overhead_tokens=600,
                output_tokens=2_048,
                max_retries=3,
            ),
            SuiteNode(
                path="tests/eval/test_voice_liveness.py",
                keyword=None,
                calls_per_case=1,
                max_calls_per_case=2,
                direct_calls_per_case=0,
                max_direct_calls_per_case=0,
                judge_calls_per_case=1,
                input_overhead_tokens=1_500,
                output_tokens=2_048,
                max_retries=3,
            ),
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class SuiteEstimate:
    """The plan rolled up to a named suite."""

    suite_id: str
    cases: int
    expected_calls: int
    worst_calls: int
    expected_usd: float | None
    worst_usd: float | None
    unpriced_models: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RunPlan:
    """Dry-run answer: how many calls, which models are unpriced, expected and worst cost."""

    trials: int
    suites: tuple[SuiteEstimate, ...]
    expected_usd: float | None
    worst_usd: float | None
    unpriced_models: tuple[str, ...]

    @property
    def expected_calls(self) -> int:
        return sum(suite.expected_calls for suite in self.suites)

    @property
    def worst_calls(self) -> int:
        return sum(suite.worst_calls for suite in self.suites)

    def ceiling_problem(self, ceiling_usd: float | None) -> str | None:
        """Reason the plan may not start, or ``None`` when it is affordable.

        A plan is refused when any involved model has no price: ``worst_usd`` would then
        be an understatement, and a ceiling computed from an understatement is not a
        ceiling (MASTER_PLAN §9.8).
        """
        if self.unpriced_models:
            return "unpriced model(s): " + ", ".join(self.unpriced_models)
        if ceiling_usd is None:
            return None
        if self.worst_usd is None:
            return "worst-case cost is unknown"
        if self.worst_usd > ceiling_usd + 1e-12:
            return (
                f"worst-case cost {format_usd(self.worst_usd)} exceeds --max-cost-usd "
                f"{format_usd(ceiling_usd)} (expected {format_usd(self.expected_usd or 0.0)})"
            )
        return None


def _call_cost(price: ModelPrice, *, input_tokens: int, output_tokens: int) -> float:
    return input_tokens * price.input_per_token + output_tokens * price.output_per_token


def plan_run(
    *,
    cases_by_node: Mapping[str, int],
    prompt_tokens: Mapping[str, int],
    prices: Mapping[str, ModelPrice | None],
    generator_model: str,
    judge_model: str,
    direct_model: str,
    trials: int,
    suites: tuple[BaselineSuite, ...] = BASELINE_SUITES,
) -> RunPlan:
    """Build the dry-run plan from collected case counts and resolved prices.

    ``cases_by_node`` is keyed by ``SuiteNode.node_id()``; an absent key means the node was
    not collected, which is a planning error rather than "zero cases".
    """
    model_prices = {
        "generator": (generator_model, prices.get(generator_model)),
        "judge": (judge_model, prices.get(judge_model)),
        "direct": (direct_model, prices.get(direct_model)),
    }
    suite_estimates: list[SuiteEstimate] = []
    for suite in suites:
        prompt_token_count = max((prompt_tokens.get(name, 0) for name in suite.prompt_names), default=0)
        cases = 0
        expected_calls = 0
        worst_calls = 0
        expected_usd: float | None = 0.0
        worst_usd: float | None = 0.0
        unpriced: set[str] = set()
        for node in suite.nodes:
            node_cases = cases_by_node.get(node.node_id())
            if node_cases is None:
                msg = f"suite {suite.suite_id}: node {node.node_id()} was not collected"
                raise KeyError(msg)
            cases += node_cases
            input_tokens = prompt_token_count + node.input_overhead_tokens
            attempts = node.max_retries + 1
            slots = (
                ("generator", node.calls_per_case, node.max_calls_per_case),
                ("direct", node.direct_calls_per_case, node.max_direct_calls_per_case),
                ("judge", node.judge_calls_per_case, node.judge_calls_per_case),
            )
            for slot, expected_per_case, max_per_case in slots:
                if expected_per_case == 0 and max_per_case == 0:
                    continue
                model, price = model_prices[slot]
                expected_calls += node_cases * expected_per_case
                worst_calls += node_cases * max_per_case * attempts
                if price is None:
                    unpriced.add(model)
                    expected_usd = None
                    worst_usd = None
                    continue
                if slot == "judge":
                    cost_in, cost_out = JUDGE_INPUT_TOKENS, JUDGE_OUTPUT_TOKENS
                else:
                    cost_in, cost_out = input_tokens, node.output_tokens
                if expected_usd is not None:
                    expected_usd += (
                        node_cases * expected_per_case * _call_cost(price, input_tokens=cost_in, output_tokens=cost_out)
                    )
                if worst_usd is not None:
                    worst_usd += (
                        node_cases * max_per_case * attempts * _call_cost(price, input_tokens=cost_in, output_tokens=cost_out)
                    )
        suite_estimates.append(
            SuiteEstimate(
                suite_id=suite.suite_id,
                cases=cases,
                expected_calls=expected_calls * trials,
                worst_calls=worst_calls * trials,
                expected_usd=None if expected_usd is None else expected_usd * trials,
                worst_usd=None if worst_usd is None else worst_usd * trials,
                unpriced_models=tuple(sorted(unpriced)),
            ),
        )
    priced = all(suite.expected_usd is not None for suite in suite_estimates)
    return RunPlan(
        trials=trials,
        suites=tuple(suite_estimates),
        expected_usd=math.fsum(suite.expected_usd or 0.0 for suite in suite_estimates) if priced else None,
        worst_usd=(
            math.fsum(suite.worst_usd or 0.0 for suite in suite_estimates)
            if all(suite.worst_usd is not None for suite in suite_estimates)
            else None
        ),
        unpriced_models=tuple(sorted({model for suite in suite_estimates for model in suite.unpriced_models})),
    )


def prompt_token_estimate(texts: Mapping[str, str]) -> dict[str, int]:
    """Per-prompt token estimate used as the input side of the plan."""
    return {name: estimate_tokens(text) for name, text in texts.items()}


__all__ = [
    "BASELINE_SUITES",
    "JUDGE_INPUT_TOKENS",
    "JUDGE_OUTPUT_TOKENS",
    "BaselineSuite",
    "RunPlan",
    "SuiteEstimate",
    "SuiteNode",
    "plan_run",
    "prompt_token_estimate",
]
