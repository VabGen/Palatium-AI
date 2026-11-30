# src/palatium_ai/application/agents/evals/hardening/ab.py

"""A/B runner for the three worker prompts with no live suite (MASTER_PLAN §9.4–§9.6).

``analyst``, ``coder`` and ``text_ingestor`` are measured by running the real agent twice:
once against the prompt module from a git ref, once against the working tree. Grading is
code-only (``graders.py``), the decision uses ``common`` metrics, and the recording port
proves which text the model actually saw. The A/B is refused when the two prompt versions
turn out to be indistinguishable — a "not worse" verdict on identical text is noise.
"""

from __future__ import annotations

import math

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import fmean, pstdev
from typing import TYPE_CHECKING, Any, Literal

from palatium_ai.application.agents.analyst import ANALYST_CONFIG
from palatium_ai.application.agents.coder import CODER_CONFIG
from palatium_ai.application.agents.evals.cassette import (
    run_analyst_cassette,
    run_coder_cassette,
    run_text_ingestor_cassette,
)
from palatium_ai.application.agents.evals.hardening.graders import CaseGrade, grade_case
from palatium_ai.application.agents.evals.hardening.pricing import (
    CostCeilingExceededError,
    CostLedger,
    ModelPrice,
    format_usd,
)
from palatium_ai.application.agents.evals.hardening.prompt_source import (
    PromptSourceError,
    PromptVariant,
    blob_text,
    discriminating_markers,
    module_name_for,
    overridden_prompt,
    variant_from_ref,
    variant_from_working_tree,
)
from palatium_ai.application.agents.evals.hardening.recording_llm import PromptWitness, RecordingLLM
from palatium_ai.application.agents.evals.prompt_revisions import hash_bytes
from palatium_ai.application.agents.evals.runner import load_agent_tasks
from palatium_ai.application.agents.text_ingestor import TEXT_INGESTOR_CONFIG
from palatium_ai.domain.agents.evals import EVAL_BASELINE_TOLERANCE

if TYPE_CHECKING:
    from palatium_ai.domain.agents.agent_config import AgentConfig
    from palatium_ai.domain.ports.llm import LLMPort

#: Prompt surface per A/B agent. ``text_ingestor`` swaps the prompt **and** its builder:
#: the builder decides what the user message looks like, so a prompt-only swap would
#: leave half of the old contract in place (MASTER_PLAN §9.5).
AGENT_PROMPTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "analyst": (
        "src/palatium_ai/application/agents/analyst/prompts.py",
        ("ANALYST_SYSTEM_PROMPT",),
    ),
    "coder": (
        "src/palatium_ai/application/agents/coder/prompts.py",
        ("CODER_SYSTEM_PROMPT",),
    ),
    "text_ingestor": (
        "src/palatium_ai/application/agents/text_ingestor/prompts.py",
        ("TEXT_INGESTOR_CONTEXT_PREFIX_SYSTEM_PROMPT", "build_context_prefix_user_prompt"),
    ),
}

#: Extra user-payload tokens per agent (task text, route plan, context summary, keys).
_OVERHEAD_TOKENS: dict[str, int] = {"analyst": 400, "coder": 500, "text_ingestor": 900}
_OUTPUT_TOKENS: dict[str, int] = {"analyst": 600, "coder": 900, "text_ingestor": 400}
_VARIANT_LABELS = ("old", "new")
Verdict = Literal["not_worse", "regressed", "no_data"]


@dataclass(frozen=True, slots=True)
class VariantPlan:
    """One variant's prompt file hash and how many calls it needs."""

    label: str
    prompt_sha256: str
    changed_names: tuple[str, ...]
    calls_per_trial: int


@dataclass(frozen=True, slots=True)
class AgentPlan:
    """Dry-run estimate for one agent's A/B."""

    agent_id: str
    cases: int
    trials: int
    calls_per_trial: int
    llm_cases_per_trial: int
    variants: tuple[VariantPlan, ...]
    expected_calls: int
    worst_calls: int
    expected_usd: float | None
    worst_usd: float | None
    prompt_measurable: bool
    note: str


@dataclass(frozen=True, slots=True)
class AbPlan:
    """Whole A/B dry-run plan."""

    trial_count: int
    agents: tuple[AgentPlan, ...]
    expected_usd: float | None
    worst_usd: float | None
    unpriced_models: tuple[str, ...]
    problems: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MetricSummary:
    """Mean/stdev of a 0/1 metric across case runs."""

    mean: float
    std: float
    n: int


@dataclass(frozen=True, slots=True)
class VariantResult:
    """One side of the A/B."""

    label: str
    prompt_sha256: str
    llm_calls: int
    common_pass_rate: float
    new_contract_pass_rate: float
    metrics: dict[str, MetricSummary]


@dataclass(frozen=True, slots=True)
class AbDecision:
    """The gated verdict: only ``common`` metrics move it."""

    metric: str
    old: float
    new: float
    delta: float
    tolerance: float
    verdict: Verdict
    new_contract_delta: float | None


@dataclass(frozen=True, slots=True)
class AgentAbReport:
    """Full artifact for one agent."""

    agent_id: str
    trials: int
    baseline_ref: str
    cases: int
    variants: dict[str, VariantResult]
    decision: AbDecision
    cost_usd: float
    per_case: dict[str, tuple[dict[str, Any], ...]]


@dataclass(frozen=True, slots=True)
class CaseRun:
    """One graded (case, trial) observation."""

    case_id: str
    trial: int
    grade: CaseGrade


def config_for(agent_id: str, *, model: str) -> AgentConfig:
    """Agent config with the evaluator's model pinned (the A/B prices that model)."""
    base: AgentConfig
    if agent_id == "analyst":
        base = ANALYST_CONFIG
    elif agent_id == "coder":
        base = CODER_CONFIG
    elif agent_id == "text_ingestor":
        base = TEXT_INGESTOR_CONFIG
    else:
        msg = f"no A/B config for agent {agent_id!r}"
        raise KeyError(msg)
    return base.model_copy(update={"llm_model": model})


def llm_cases(agent_id: str, task: dict[str, Any]) -> int:
    """How many provider calls one task needs (text_ingestor only enriches when asked)."""
    if agent_id == "text_ingestor":
        raw_input = task.get("input")
        return 1 if isinstance(raw_input, dict) and raw_input.get("enrich_context_prefix") is True else 0
    return 1


def load_variants(
    repo_root: Path,
    *,
    agent_id: str,
    baseline_ref: str,
) -> tuple[PromptVariant, PromptVariant, tuple[str, ...], dict[str, tuple[str, str]]]:
    """Load both variants plus the names that actually differ and their unique markers."""
    relative_path, names = AGENT_PROMPTS[agent_id]
    old = variant_from_ref(repo_root, ref=baseline_ref, relative_path=relative_path, names=names, label=baseline_ref)
    new = variant_from_working_tree(relative_path=relative_path, names=names, label="working-tree")
    changed = tuple(name for name in names if old.values[name] != new.values[name])
    markers: dict[str, tuple[str, str]] = {}
    for name in changed:
        old_value = old.values[name]
        new_value = new.values[name]
        if not isinstance(old_value, str) or not isinstance(new_value, str):
            continue
        pair = discriminating_markers(old_value, new_value)
        if pair is not None:
            markers[name] = pair
    return old, new, changed, markers


def split_system_markers(markers: Mapping[str, tuple[str, str]]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Old/new markers that belong to the system turn.

    Only the prompt constants do: ``build_context_prefix_user_prompt`` decides the *user*
    message, so requiring its marker in the system message would fail a correct swap.
    """
    system_names = [name for name in markers if name.endswith("_SYSTEM_PROMPT")]
    return (
        tuple(markers[name][0] for name in system_names),
        tuple(markers[name][1] for name in system_names),
    )


def prompt_hashes(repo_root: Path, *, agent_id: str, baseline_ref: str) -> tuple[str, str]:
    """LF-normalised sha256 of the prompt file at ``baseline_ref`` and in the working tree."""
    relative_path, _ = AGENT_PROMPTS[agent_id]
    old_source = blob_text(repo_root, baseline_ref, relative_path)
    return hash_bytes(old_source.encode("utf-8")), hash_bytes((repo_root / relative_path).read_bytes())


def agent_swap_report(repo_root: Path, *, agent_id: str, baseline_ref: str) -> tuple[int, int]:
    """``(old_sites, new_sites)`` for one A/B agent, without calling a provider.

    Both sides are entered and verified, so a swap that cannot reach an import site fails
    here instead of after the first paid call.

    Raises:
        PromptSourceError: a variant is unreadable or uses an unsupported import form.
        PromptSubstitutionError: a patched binding did not take the variant value.
    """
    old, new, _changed, _markers = load_variants(repo_root, agent_id=agent_id, baseline_ref=baseline_ref)
    relative_path, _names = AGENT_PROMPTS[agent_id]
    target_module = module_name_for(relative_path)
    with overridden_prompt(old, repo_root=repo_root, target_module=target_module) as first:
        first.verify()
        old_sites = len(first.sites)
    with overridden_prompt(new, repo_root=repo_root, target_module=target_module) as second:
        second.verify()
        new_sites = len(second.sites)
    return old_sites, new_sites


def plan_ab(
    *,
    repo_root: Path,
    baseline_ref: str,
    agents: Sequence[str],
    trials: int,
    generator_model: str,
    prices: dict[str, ModelPrice | None],
) -> AbPlan:
    """Dry-run: count cases/calls and price the worst case without touching a provider."""
    agent_plans: list[AgentPlan] = []
    problems: list[str] = []
    price = prices.get(generator_model)
    for agent_id in agents:
        tasks = load_agent_tasks(agent_id)
        old, _new, changed, markers = load_variants(repo_root, agent_id=agent_id, baseline_ref=baseline_ref)
        old_hash, working_hash = prompt_hashes(repo_root, agent_id=agent_id, baseline_ref=baseline_ref)
        per_trial_calls = sum(llm_cases(agent_id, task) for task in tasks)
        retries = config_for(agent_id, model=generator_model).max_retries
        expected_calls = per_trial_calls * trials * len(_VARIANT_LABELS)
        worst_calls = per_trial_calls * trials * len(_VARIANT_LABELS) * (retries + 1)
        measurable = bool(markers)
        if not measurable:
            problems.append(
                f"{agent_id}: prompt versions are indistinguishable "
                f"(changed names: {', '.join(changed) or 'none'}); A/B would measure nothing",
            )
        prompt_chars = max((len(value) for value in _new.values.values() if isinstance(value, str)), default=0)
        prompt_tokens = prompt_chars // 4
        if price is None:
            expected_usd: float | None = None
            worst_usd: float | None = None
        else:
            per_call = (prompt_tokens + _OVERHEAD_TOKENS[agent_id]) * price.input_per_token + _OUTPUT_TOKENS[
                agent_id
            ] * price.output_per_token
            expected_usd = per_call * expected_calls
            worst_usd = per_call * worst_calls
        agent_plans.append(
            AgentPlan(
                agent_id=agent_id,
                cases=len(tasks),
                trials=trials,
                calls_per_trial=per_trial_calls,
                llm_cases_per_trial=per_trial_calls,
                variants=(
                    VariantPlan(
                        label=baseline_ref,
                        prompt_sha256=old_hash,
                        changed_names=changed,
                        calls_per_trial=per_trial_calls,
                    ),
                    VariantPlan(
                        label="working-tree",
                        prompt_sha256=working_hash,
                        changed_names=changed,
                        calls_per_trial=per_trial_calls,
                    ),
                ),
                expected_calls=expected_calls,
                worst_calls=worst_calls,
                expected_usd=expected_usd,
                worst_usd=worst_usd,
                prompt_measurable=measurable,
                note=(f"old values: {len(old.values)}; markers: {', '.join(sorted(markers)) or 'none'}; max_retries={retries}"),
            ),
        )
    priced = [plan for plan in agent_plans if plan.expected_usd is not None]
    expected_total = None if len(priced) != len(agent_plans) else math.fsum(plan.expected_usd or 0.0 for plan in priced)
    worst_total = None if len(priced) != len(agent_plans) else math.fsum(plan.worst_usd or 0.0 for plan in priced)
    return AbPlan(
        trial_count=trials,
        agents=tuple(agent_plans),
        expected_usd=expected_total,
        worst_usd=worst_total,
        unpriced_models=() if price is not None else (generator_model,),
        problems=tuple(problems),
    )


def _summarise(values: Sequence[bool]) -> MetricSummary:
    numeric = [1.0 if value else 0.0 for value in values]
    if not numeric:
        return MetricSummary(mean=0.0, std=0.0, n=0)
    return MetricSummary(mean=fmean(numeric), std=pstdev(numeric) if len(numeric) > 1 else 0.0, n=len(numeric))


def summarise_variant(label: str, prompt_sha256: str, runs: Sequence[CaseRun], llm_calls: int) -> VariantResult:
    """Roll per-run grades into pass rates plus per-metric means."""
    by_metric: dict[str, list[bool]] = defaultdict(list)
    for run in runs:
        for metric in run.grade.metrics:
            by_metric[metric.name].append(metric.passed)
    return VariantResult(
        label=label,
        prompt_sha256=prompt_sha256,
        llm_calls=llm_calls,
        common_pass_rate=fmean([1.0 if run.grade.common_passed else 0.0 for run in runs]) if runs else 0.0,
        new_contract_pass_rate=fmean([1.0 if run.grade.new_contract_passed else 0.0 for run in runs]) if runs else 0.0,
        metrics={name: _summarise(values) for name, values in by_metric.items()},
    )


def decide(old: VariantResult, new: VariantResult) -> AbDecision:
    """Verdict from ``common`` pass rates only; the new contract is reported beside it."""
    if old.common_pass_rate <= 0.0 and not old.metrics:
        return AbDecision(
            metric="common_case_pass_rate",
            old=old.common_pass_rate,
            new=new.common_pass_rate,
            delta=0.0,
            tolerance=EVAL_BASELINE_TOLERANCE,
            verdict="no_data",
            new_contract_delta=None,
        )
    delta = new.common_pass_rate - old.common_pass_rate
    verdict: Verdict = "not_worse" if delta >= -EVAL_BASELINE_TOLERANCE else "regressed"
    return AbDecision(
        metric="common_case_pass_rate",
        old=old.common_pass_rate,
        new=new.common_pass_rate,
        delta=delta,
        tolerance=EVAL_BASELINE_TOLERANCE,
        verdict=verdict,
        new_contract_delta=new.new_contract_pass_rate - old.new_contract_pass_rate,
    )


async def _invoke(agent_id: str, task: dict[str, Any], port: LLMPort, config: AgentConfig) -> dict[str, Any]:
    if agent_id == "analyst":
        return await run_analyst_cassette(task, llm=port, config=config)
    if agent_id == "coder":
        return await run_coder_cassette(task, llm=port, config=config)
    if agent_id == "text_ingestor":
        return await run_text_ingestor_cassette(task, llm=port, config=config, include_chunks=True)
    msg = f"no A/B runner for agent {agent_id!r}"
    raise KeyError(msg)


async def _collect(
    *,
    agent_id: str,
    tasks: Sequence[dict[str, Any]],
    trials: int,
    port: RecordingLLM,
    config: AgentConfig,
) -> list[CaseRun]:
    runs: list[CaseRun] = []
    for trial in range(trials):
        for task in tasks:
            output = await _invoke(agent_id, task, port, config)
            if port.ledger.blocked_reason is not None:
                raise CostCeilingExceededError(port.ledger.blocked_reason)
            case_id = str(task.get("id") or task.get("task_id") or "case")
            runs.append(CaseRun(case_id=case_id, trial=trial, grade=grade_case(agent_id, task, output)))
    return runs


def _per_case(runs: Sequence[CaseRun]) -> tuple[dict[str, Any], ...]:
    grouped: dict[str, list[CaseGrade]] = defaultdict(list)
    for run in runs:
        grouped[run.case_id].append(run.grade)
    payload: list[dict[str, Any]] = []
    for case_id, grades in grouped.items():
        payload.append(
            {
                "id": case_id,
                "runs": len(grades),
                "common_pass_rate": fmean([1.0 if grade.common_passed else 0.0 for grade in grades]),
                "new_contract_pass_rate": fmean([1.0 if grade.new_contract_passed else 0.0 for grade in grades]),
                "failed_metrics": sorted(
                    {metric.name for grade in grades for metric in grade.metrics if not metric.passed},
                ),
            },
        )
    return tuple(payload)


async def run_ab(
    *,
    repo_root: Path,
    baseline_ref: str,
    agents: Sequence[str],
    trials: int,
    generator_model: str,
    make_llm: Callable[[], LLMPort],
    ceiling_usd: float | None,
    overrides: dict[str, ModelPrice],
    call_log: Path | None,
) -> tuple[AgentAbReport, ...]:
    """Execute the A/B for every agent; abort as soon as the ledger refuses a call.

    Raises:
        PromptSourceError: the two prompt versions cannot be told apart.
        CostCeilingExceededError: a call would cross the ceiling.
    """
    ledger = CostLedger(ceiling_usd=ceiling_usd)
    reports: list[AgentAbReport] = []
    for agent_id in agents:
        old, _new, _changed, markers = load_variants(repo_root, agent_id=agent_id, baseline_ref=baseline_ref)
        if not markers:
            msg = f"{agent_id}: prompt versions are indistinguishable — refusing a meaningless A/B"
            raise PromptSourceError(msg)
        old_hash, working_hash = prompt_hashes(repo_root, agent_id=agent_id, baseline_ref=baseline_ref)
        relative_path, _names = AGENT_PROMPTS[agent_id]
        target_module = module_name_for(relative_path)
        old_markers = tuple(marker[0] for marker in markers.values())
        new_markers = tuple(marker[1] for marker in markers.values())
        old_system, new_system = split_system_markers(markers)
        tasks = load_agent_tasks(agent_id)
        config = config_for(agent_id, model=generator_model)
        results: dict[str, VariantResult] = {}
        all_runs: dict[str, list[CaseRun]] = {}
        spent_before = ledger.spent_usd
        sides = (
            ("old", old_markers, new_markers, old_system, new_system),
            ("new", new_markers, old_markers, new_system, old_system),
        )
        for label, expected, forbidden, system_expected, system_forbidden in sides:
            port = RecordingLLM(
                inner=make_llm(),
                ledger=ledger,
                witness=PromptWitness(
                    expected=expected,
                    forbidden=forbidden,
                    system_expected=system_expected,
                    system_forbidden=system_forbidden,
                ),
                overrides=overrides,
                sink=call_log.with_name(f"{call_log.stem}_{agent_id}_{label}.jsonl") if call_log else None,
                forced_model=generator_model,
            )
            if label == "old":
                with overridden_prompt(old, repo_root=repo_root, target_module=target_module) as override:
                    override.verify()
                    runs = await _collect(agent_id=agent_id, tasks=tasks, trials=trials, port=port, config=config)
            else:
                runs = await _collect(agent_id=agent_id, tasks=tasks, trials=trials, port=port, config=config)
            port.witness.assert_substituted()
            results[label] = summarise_variant(
                label,
                old_hash if label == "old" else working_hash,
                runs,
                len(port.records),
            )
            all_runs[label] = runs
        decision = decide(results["old"], results["new"])
        reports.append(
            AgentAbReport(
                agent_id=agent_id,
                trials=trials,
                baseline_ref=baseline_ref,
                cases=len(tasks),
                variants={"old": results["old"], "new": results["new"]},
                decision=decision,
                cost_usd=ledger.spent_usd - spent_before,
                per_case={
                    "old": _per_case(all_runs["old"]),
                    "new": _per_case(all_runs["new"]),
                },
            ),
        )
    return tuple(reports)


def render_plan(plan: AbPlan) -> str:
    """Human-readable dry-run table (the format is the CLI contract)."""
    lines = [
        f"A/B dry-run: trials={plan.trial_count}",
        "agent          cases  llm/trial  expected_calls  worst_calls  expected      worst        measurable",
    ]
    for agent in plan.agents:
        expected = "UNPRICED" if agent.expected_usd is None else format_usd(agent.expected_usd)
        worst = "UNPRICED" if agent.worst_usd is None else format_usd(agent.worst_usd)
        lines.append(
            f"{agent.agent_id:<14} {agent.cases:>5}  {agent.llm_cases_per_trial:>9}  {agent.expected_calls:>14}  "
            f"{agent.worst_calls:>11}  {expected:>12}  {worst:>12}  {'yes' if agent.prompt_measurable else 'NO'}",
        )
    expected_total = "UNPRICED" if plan.expected_usd is None else format_usd(plan.expected_usd)
    worst_total = "UNPRICED" if plan.worst_usd is None else format_usd(plan.worst_usd)
    lines.append(f"total: expected {expected_total}, worst {worst_total}")
    if plan.unpriced_models:
        lines.append("unpriced model(s): " + ", ".join(plan.unpriced_models))
    lines.extend("PROBLEM: " + problem for problem in plan.problems)
    return "\n".join(lines)


def render_report(report: AgentAbReport) -> str:
    """Human-readable A/B verdict (one block per agent)."""
    old = report.variants["old"]
    new = report.variants["new"]
    lines = [
        f"{report.agent_id}: verdict={report.decision.verdict} "
        f"(common {old.common_pass_rate:.2f} -> {new.common_pass_rate:.2f}, "
        f"delta {report.decision.delta:+.2f}, tol {report.decision.tolerance:.2f})",
        f"  llm calls: old={old.llm_calls} new={new.llm_calls}; cost {format_usd(report.cost_usd)}",
        f"  new-contract pass rate: old={old.new_contract_pass_rate:.2f} new={new.new_contract_pass_rate:.2f} (report only)",
    ]
    names = sorted(set(old.metrics) | set(new.metrics))
    for name in names:
        summary_old = old.metrics.get(name)
        summary_new = new.metrics.get(name)
        lines.append(
            f"  {name:<28} old={(summary_old.mean if summary_old else 0.0):.2f} "
            f"new={(summary_new.mean if summary_new else 0.0):.2f}",
        )
    return "\n".join(lines)


__all__ = [
    "AGENT_PROMPTS",
    "AbDecision",
    "AbPlan",
    "AgentAbReport",
    "AgentPlan",
    "CaseRun",
    "MetricSummary",
    "VariantResult",
    "agent_swap_report",
    "config_for",
    "decide",
    "llm_cases",
    "load_variants",
    "plan_ab",
    "render_plan",
    "render_report",
    "run_ab",
    "split_system_markers",
    "summarise_variant",
]
