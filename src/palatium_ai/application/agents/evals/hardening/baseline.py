# src/palatium_ai/application/agents/evals/hardening/baseline.py

"""Live baseline runner: fixed git ref, measured calls, strict cost ceiling (§9.3–§9.8).

The suites are run through pytest rather than re-implemented: the test bodies are the
contract, and a copy would drift on the first edit. This module owns only what the tests
cannot own — the prompt variant from a fixed ref, the call log, the price ceiling and the
"working tree unchanged" guard.

``--dry-run`` collects the same nodes (no provider calls) and prices the *worst* case,
including agent retries, so the operator approves a number that cannot be exceeded.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ElementTree

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean, pstdev
from typing import TYPE_CHECKING, Any, Literal

from palatium_ai.application.agents.evals.hardening.pricing import (
    ModelPrice,
    estimate_tokens,
    format_usd,
)
from palatium_ai.application.agents.evals.hardening.prompt_source import (
    PromptOverride,
    PromptSourceError,
    blob_text,
    discriminating_markers,
    module_name_for,
    resolve_commit,
    run_git,
    variant_from_ref,
    variant_from_working_tree,
)
from palatium_ai.application.agents.evals.hardening.suites import (
    BASELINE_SUITES,
    BaselineSuite,
    RunPlan,
    SuiteNode,
    plan_run,
)
from palatium_ai.application.agents.evals.prompt_revisions import hash_bytes
from palatium_ai.core.logging import get_logger
from palatium_ai.core.logging.redact import redact_text
from palatium_ai.core.security.secret_scanner import secret_pattern_labels

if TYPE_CHECKING:
    from collections.abc import Sequence

logger = get_logger(__name__)

#: Which prompt text the run loads: the fixed git ref (baseline) or the working tree.
PromptSourceName = Literal["ref", "working"]

PLUGIN_MODULE = "palatium_ai.application.agents.evals.hardening.pytest_plugin"
SPEC_ENV = "PALATIUM_EVAL_HARDENING_SPEC"
_COLLECTED = re.compile(r"(\d+)/(\d+) tests collected")
_COLLECTED_SIMPLE = re.compile(r"(\d+) tests? collected")


class WorktreeDirtyError(RuntimeError):
    """The working tree changed while the run was in progress — the artifact is void."""


def _prompt_source_name(raw: object) -> PromptSourceName:
    """Narrow a serialised source name; an unknown value is a corrupted spec, not a default."""
    return "working" if str(raw) == "working" else "ref"


@dataclass(frozen=True, slots=True)
class RunSpec:
    """JSON handed to the pytest plugin (one node of one trial)."""

    suite_id: str
    repo_root: str
    baseline_ref: str
    prompt_path: str
    prompt_names: tuple[str, ...]
    witness_expected: tuple[str, ...]
    witness_forbidden: tuple[str, ...]
    system_expected: tuple[str, ...]
    system_forbidden: tuple[str, ...]
    generator_provider: str
    judge_provider: str
    generator_model: str
    judge_model: str
    direct_model: str
    ceiling_usd: float | None
    prices: dict[str, dict[str, Any]]
    call_log: str
    summary_path: str
    #: ``ref`` measures the fixed baseline text; ``working`` measures the tree as it is.
    prompt_source: PromptSourceName = "ref"
    #: Hash of the prompt module text actually loaded for this run.
    prompt_sha256: str = ""
    #: Raw response bodies sink (one JSON object per call).
    raw_sink: str = ""
    #: Gateway version observed by the runner, recorded on every call record.
    gateway_version: str = ""

    def repo_root_path(self) -> Path:
        return Path(self.repo_root)

    def price_overrides(self) -> dict[str, ModelPrice]:
        """Operator-stated prices, in the form the recording port expects."""
        return {
            name: ModelPrice(
                model=name,
                input_per_token=float(payload["input_per_token"]),
                output_per_token=float(payload["output_per_token"]),
                source=str(payload.get("source", "operator_override")),
            )
            for name, payload in self.prices.items()
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "suite_id": self.suite_id,
            "repo_root": self.repo_root,
            "baseline_ref": self.baseline_ref,
            "prompt_path": self.prompt_path,
            "prompt_names": list(self.prompt_names),
            "witness_expected": list(self.witness_expected),
            "witness_forbidden": list(self.witness_forbidden),
            "system_expected": list(self.system_expected),
            "system_forbidden": list(self.system_forbidden),
            "generator_provider": self.generator_provider,
            "judge_provider": self.judge_provider,
            "generator_model": self.generator_model,
            "judge_model": self.judge_model,
            "direct_model": self.direct_model,
            "ceiling_usd": self.ceiling_usd,
            "prices": self.prices,
            "call_log": self.call_log,
            "summary_path": self.summary_path,
            "prompt_source": self.prompt_source,
            "prompt_sha256": self.prompt_sha256,
            "raw_sink": self.raw_sink,
            "gateway_version": self.gateway_version,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> RunSpec:
        return cls(
            suite_id=str(payload["suite_id"]),
            repo_root=str(payload["repo_root"]),
            baseline_ref=str(payload["baseline_ref"]),
            prompt_path=str(payload["prompt_path"]),
            prompt_names=tuple(str(item) for item in payload.get("prompt_names", ())),
            witness_expected=tuple(str(item) for item in payload.get("witness_expected", ())),
            witness_forbidden=tuple(str(item) for item in payload.get("witness_forbidden", ())),
            system_expected=tuple(str(item) for item in payload.get("system_expected", payload.get("witness_expected", ()))),
            system_forbidden=tuple(str(item) for item in payload.get("system_forbidden", payload.get("witness_forbidden", ()))),
            generator_provider=str(payload.get("generator_provider", "openai")),
            judge_provider=str(payload.get("judge_provider", "qwen")),
            generator_model=str(payload["generator_model"]),
            judge_model=str(payload["judge_model"]),
            direct_model=str(payload.get("direct_model") or payload["generator_model"]),
            ceiling_usd=None if payload.get("ceiling_usd") is None else float(payload["ceiling_usd"]),
            prices={str(name): dict(value) for name, value in dict(payload.get("prices", {})).items()},
            call_log=str(payload["call_log"]),
            summary_path=str(payload["summary_path"]),
            prompt_source=_prompt_source_name(payload.get("prompt_source")),
            prompt_sha256=str(payload.get("prompt_sha256", "")),
            raw_sink=str(payload.get("raw_sink", "")),
            gateway_version=str(payload.get("gateway_version", "")),
        )


@dataclass(slots=True)
class NodeRun:
    """One pytest invocation (node × trial)."""

    node_id: str
    trial: int
    exit_code: int
    passed: int
    failed: int
    errors: int
    skipped: int
    cases: tuple[dict[str, Any], ...]
    calls: int
    cost_usd: float
    blocked_reason: str | None = None
    #: Model ids the provider reported for this node (the gateway may route a tier alias).
    models: tuple[str, ...] = ()
    #: Attempts that produced no completion (provider/gateway error) — the trial is partial.
    failures: int = 0


@dataclass(slots=True)
class SuiteRun:
    """All nodes for one suite across all trials."""

    suite_id: str
    prompt_hash_old: str
    prompt_hash_working: str
    prompt_effect: str
    prompt_source: PromptSourceName = "ref"
    prompt_hash_loaded: str = ""
    nodes: list[NodeRun] = field(default_factory=list)

    def _trial_runs(self, trial: int) -> list[NodeRun]:
        return [run for run in self.nodes if run.trial == trial]

    def trial_incomplete_reasons(self, trial: int, *, expected_nodes: int) -> list[str]:
        """Why this trial is not a measurement. Empty means it is one.

        A failing assertion is data (the suite's verdict), not a broken attempt. An
        exception, a skip, a failed witness or a node that never ran means the trial
        measured nothing, and averaging it as if it had would be a silent lie.
        """
        runs = self._trial_runs(trial)
        reasons: list[str] = []
        if len(runs) < expected_nodes:
            reasons.append(f"trial {trial}: {len(runs)}/{expected_nodes} nodes ran")
        for run in runs:
            if run.blocked_reason:
                reasons.append(f"trial {trial}: {run.node_id} blocked — {run.blocked_reason}")
            if run.errors:
                reasons.append(f"trial {trial}: {run.node_id} has {run.errors} error(s)")
            if run.skipped:
                reasons.append(f"trial {trial}: {run.node_id} skipped {run.skipped} case(s)")
            if run.failures:
                reasons.append(f"trial {trial}: {run.node_id} had {run.failures} failed provider call(s)")
            if run.exit_code not in (0, 1) and not run.cases:
                reasons.append(f"trial {trial}: {run.node_id} pytest exit {run.exit_code} with no cases")
            if run.calls == 0 and not run.blocked_reason:
                reasons.append(f"trial {trial}: {run.node_id} made no LLM call")
        return reasons

    def trial_summaries(self, trials: int, *, expected_nodes: int | None = None) -> list[dict[str, Any]]:
        nodes_per_trial = expected_nodes if expected_nodes is not None else len(self.nodes) // max(1, trials)
        summaries: list[dict[str, Any]] = []
        for trial in range(trials):
            runs = self._trial_runs(trial)
            passed = sum(run.passed for run in runs)
            failed = sum(run.failed for run in runs)
            errors = sum(run.errors for run in runs)
            skipped = sum(run.skipped for run in runs)
            total = passed + failed + errors
            case_outcomes: dict[str, bool] = {}
            for run in runs:
                for case in run.cases:
                    name = str(case["name"])
                    outcome_ok = case["outcome"] == "passed"
                    case_outcomes[name] = case_outcomes.get(name, True) and outcome_ok
            reasons = self.trial_incomplete_reasons(trial, expected_nodes=nodes_per_trial)
            summaries.append(
                {
                    "trial": trial,
                    "passed": passed,
                    "failed": failed,
                    "errors": errors,
                    "skipped": skipped,
                    "total": total,
                    "pass_rate": (passed / total) if total else 0.0,
                    "calls": sum(run.calls for run in runs),
                    "cost_usd": sum(run.cost_usd for run in runs),
                    "failed_cases": [case["name"] for run in runs for case in run.cases if case["outcome"] != "passed"],
                    "case_outcomes": case_outcomes,
                    "measured": not reasons,
                    "incomplete_reasons": reasons,
                },
            )
        return summaries

    def as_dict(self, *, trials: int, expected_nodes: int | None = None) -> dict[str, Any]:
        summaries = self.trial_summaries(trials, expected_nodes=expected_nodes)
        measured = [item for item in summaries if item["measured"]]
        rates = [float(item["pass_rate"]) for item in measured]
        reasons = [reason for item in summaries for reason in item["incomplete_reasons"]]
        return {
            "suite_id": self.suite_id,
            "prompt_source": self.prompt_source,
            "prompt_hash_old": self.prompt_hash_old,
            "prompt_hash_working": self.prompt_hash_working,
            "prompt_hash_loaded": self.prompt_hash_loaded,
            "prompt_effect": self.prompt_effect,
            "trials": summaries,
            "trials_requested": trials,
            "trials_measured": len(measured),
            "complete": len(measured) == trials,
            "partial": len(measured) != trials,
            "incomplete_reasons": reasons,
            # The mean covers measured trials only; ``partial`` above says it is a subset.
            "pass_rate_mean": fmean(rates) if rates else 0.0,
            "pass_rate_std": pstdev(rates) if len(rates) > 1 else 0.0,
            "calls": sum(int(item["calls"]) for item in summaries),
            "cost_usd": sum(float(item["cost_usd"]) for item in summaries),
            "blocked_reasons": sorted({run.blocked_reason for run in self.nodes if run.blocked_reason}),
        }


def git_status(repo_root: Path, *, ignore_prefixes: Sequence[str] = ()) -> tuple[str, ...]:
    """Porcelain lines, minus the runner's own artifact directory (untracked by design)."""
    lines = [line for line in run_git(repo_root, "status", "--porcelain").splitlines() if line.strip()]
    prefixes = tuple(prefix.rstrip("/") for prefix in ignore_prefixes if prefix.strip())
    if not prefixes:
        return tuple(lines)
    kept: list[str] = []
    for line in lines:
        path = line[3:].strip().strip('"')
        if any(path == prefix or path.startswith(prefix + "/") for prefix in prefixes):
            continue
        kept.append(line)
    return tuple(kept)


def collect_case_count(repo_root: Path, node: SuiteNode, *, timeout_seconds: int = 300) -> int:
    """Run pytest collection (no test bodies executed, no provider calls)."""
    command = [sys.executable, "-m", "pytest", node.path, "--collect-only", "-q", "-p", "no:cacheprovider"]
    if node.keyword:
        command.extend(["-k", node.keyword])
    completed = subprocess.run(  # noqa: S603 - fixed argv from the suite table
        command,
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout_seconds,
        check=False,
        env={**os.environ, "PYTEST_ADDOPTS": ""},
    )
    output = f"{completed.stdout}\n{completed.stderr}"
    combined = _COLLECTED.search(output)
    if combined is not None:
        return int(combined.group(1))
    simple = _COLLECTED_SIMPLE.search(output)
    if simple is not None:
        return int(simple.group(1))
    msg = f"could not read collection count for {node.node_id()} (exit {completed.returncode})"
    raise PromptSourceError(msg)


def swap_site_report(
    repo_root: Path,
    *,
    baseline_ref: str,
    suites: tuple[BaselineSuite, ...] = BASELINE_SUITES,
) -> tuple[tuple[str, int], ...]:
    """Enter and verify the prompt override for every suite without calling a provider.

    Returns ``(suite_id, site_count)``. This is the cheap half of the measurement: it
    proves the AST sweep reaches the live module and refuses unsupported import forms, so
    a paid run cannot discover that at the first LLM call. Test modules that pytest imports
    *after* this check (`tests/**`) are patched by the plugin at import time and are not
    counted here.

    Raises:
        PromptSourceError: a prompt cannot be read, or an import form cannot be swapped.
        PromptSubstitutionError: a binding did not take the variant value.
    """
    report: list[tuple[str, int]] = []
    for suite in suites:
        variant = variant_from_ref(
            repo_root,
            ref=baseline_ref,
            relative_path=suite.prompt_path,
            names=suite.prompt_names,
            label=baseline_ref,
        )
        target_module = module_name_for(suite.prompt_path)
        with PromptOverride(variant, repo_root=repo_root, target_module=target_module) as override:
            override.verify()
            report.append((suite.suite_id, len(override.sites)))
    return tuple(report)


def plan_baseline(
    *,
    repo_root: Path,
    baseline_ref: str,
    trials: int,
    generator_model: str,
    judge_model: str,
    direct_model: str,
    prices: dict[str, ModelPrice | None],
    suites: tuple[BaselineSuite, ...] = BASELINE_SUITES,
) -> RunPlan:
    """Collect node counts and price the plan without calling a provider."""
    cases_by_node: dict[str, int] = {}
    prompt_tokens: dict[str, int] = {}
    for suite in suites:
        variant = variant_from_ref(
            repo_root,
            ref=baseline_ref,
            relative_path=suite.prompt_path,
            names=suite.prompt_names,
            label=baseline_ref,
        )
        for name, value in variant.values.items():
            if isinstance(value, str):
                prompt_tokens[name] = estimate_tokens(value)
        for node in suite.nodes:
            cases_by_node[node.node_id()] = collect_case_count(repo_root, node)
    return plan_run(
        cases_by_node=cases_by_node,
        prompt_tokens=prompt_tokens,
        prices=prices,
        generator_model=generator_model,
        judge_model=judge_model,
        direct_model=direct_model,
        trials=trials,
        suites=suites,
    )


def _read_calls(path: Path) -> tuple[int, float, tuple[str, ...], int]:
    """Call count, cost, provider-reported model ids and how many attempts failed."""
    if not path.is_file():
        return 0, 0.0, (), 0
    calls = 0
    cost = 0.0
    failures = 0
    models: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:  # pragma: no cover - a truncated write is a crash, not a datum
            continue
        calls += 1
        cost += float(payload.get("cost_usd", 0.0))
        if payload.get("attempt_failed"):
            failures += 1
            continue
        reported = str(payload.get("model") or "").strip()
        if reported and reported not in models:
            models.append(reported)
    return calls, cost, tuple(models), failures


def _parse_junit(path: Path) -> tuple[int, int, int, int, tuple[dict[str, Any], ...]]:
    if not path.is_file():
        return 0, 0, 0, 0, ()
    tree = ElementTree.parse(path)  # noqa: S314 - pytest wrote this file in this run
    cases: list[dict[str, Any]] = []
    passed = failed = errors = skipped = 0
    for case in tree.iter("testcase"):
        name = f"{case.get('classname', '')}::{case.get('name', '')}"
        outcome = "passed"
        detail = ""
        for child in case:
            tag = child.tag
            if tag == "failure":
                outcome, failed = "failed", failed + 1
                detail = (child.get("message") or "")[:300]
            elif tag == "error":
                outcome, errors = "error", errors + 1
                detail = (child.get("message") or "")[:300]
            elif tag == "skipped":
                outcome, skipped = "skipped", skipped + 1
        if outcome == "passed":
            passed += 1
        cases.append({"name": name, "outcome": outcome, "detail": detail})
    return passed, failed, errors, skipped, tuple(cases)


def clear_stale_run_artifacts(run_dir: Path) -> tuple[str, ...]:
    """Delete a previous attempt's records before this one starts.

    The sinks are opened in append mode (`recording_llm`), so a re-run into the same
    artifact directory would otherwise inherit the earlier attempt's calls: every count
    triples and the reported spend becomes the sum of runs the artifact does not describe.
    Returns the names removed, so a test can assert the truncation without a provider call.
    """
    removed: list[str] = []
    for name in ("calls.jsonl", "responses.jsonl", "junit.xml"):
        stale = run_dir / name
        if stale.is_file():
            stale.unlink()
            removed.append(name)
    return tuple(removed)


def _write_run_log(log_path: Path, stdout: str, stderr: str) -> bool:
    """Write the child's output with credentials masked; return True when one was found.

    ``pytest.log`` is the child process's stdout+stderr, and a traceback can echo the
    arguments of the call that failed — that is how a gateway key was written into a
    baseline artifact (050). Masking at the single write point covers every renderer
    (pytest, rich, LiteLLM) and every future one, because it does not depend on the
    traceback format. The boolean is the fail-closed signal for the caller: a run whose
    log carried a credential is not a measurement to trust.
    """
    raw = f"{stdout}\n{stderr}"
    leaked = bool(secret_pattern_labels(raw))
    log_path.write_text(redact_text(raw), encoding="utf-8")
    return leaked


def _run_node(
    *,
    repo_root: Path,
    spec: RunSpec,
    node: SuiteNode,
    trial: int,
    out_dir: Path,
    timeout_seconds: int,
) -> NodeRun:
    suite_id = spec.suite_id
    run_dir = out_dir / "runs" / f"{suite_id}_t{trial}_{Path(node.path).stem}"
    run_dir.mkdir(parents=True, exist_ok=True)
    clear_stale_run_artifacts(run_dir)
    junit_path = run_dir / "junit.xml"
    call_log = run_dir / "calls.jsonl"
    raw_sink = run_dir / "responses.jsonl"
    summary_path = run_dir / "summary.json"
    node_spec = replace(
        spec,
        call_log=str(call_log),
        summary_path=str(summary_path),
        raw_sink=str(raw_sink),
    )
    spec_path = run_dir / "spec.json"
    spec_path.write_text(json.dumps(node_spec.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    command = [
        sys.executable,
        "-m",
        "pytest",
        node.path,
        "-q",
        "-p",
        PLUGIN_MODULE,
        f"--junitxml={junit_path}",
        # ``--tb=line`` on purpose: the traceback is written to ``pytest.log``, and a frame
        # echo is how a gateway key reached the artifact once (050). One line per failure is
        # enough to locate it; the message, the nodeid and the case details live in
        # ``junit.xml``, and the request/response in ``calls.jsonl``/``responses.jsonl``.
        "--tb=line",
        "-p",
        "no:cacheprovider",
    ]
    if node.keyword:
        command.extend(["-k", node.keyword])
    env = {
        **os.environ,
        "PYTEST_ADDOPTS": "",
        "PALATIUM_LIVE_EVAL": "1",
        "PALATIUM_EVAL_LIVE_JUDGE": "1",
        "PALATIUM_EVAL_JUDGE_PROVIDER": node_spec.judge_provider,
        "PALATIUM_EVAL_AGENT_PROVIDER": node_spec.generator_provider,
        # LiteLLM's client-side verbosity, not the gateway container's: ``INFO`` would dump
        # request kwargs, and this process's stdout is the artifact.
        "LITELLM_LOG": "ERROR",
        SPEC_ENV: str(spec_path),
    }
    completed = subprocess.run(  # noqa: S603 - argv assembled from the suite table
        command,
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout_seconds,
        check=False,
        env=env,
    )
    leaked = _write_run_log(run_dir / "pytest.log", completed.stdout, completed.stderr)
    passed, failed, errors, skipped, cases = _parse_junit(junit_path)
    calls, cost, models, failures = _read_calls(call_log)
    blocked: str | None = None
    if summary_path.is_file():
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        blocked = summary.get("blocked_reason")
        if summary.get("calls_with_forbidden"):
            blocked = "prompt substitution missed a call site (forbidden text observed)"
        elif summary.get("witness_ok") is False and summary.get("call_count", 0) > 0:
            blocked = "no call carried the expected prompt text — the model never saw the variant"
        elif summary.get("witness_ok") is False:
            blocked = "the node made no LLM call (skipped or failed before the call) — nothing measured"
    else:
        blocked = "pytest plugin did not write a summary (collection or import failed)"
    if leaked:
        # Fail closed: the artifact is tainted. Whatever the numbers say, a run that put a
        # credential into its own log must be re-run with a rotated key (050).
        blocked = "pytest.log carried a credential (masked) — rotate the key and re-run"
    return NodeRun(
        node_id=node.node_id(),
        trial=trial,
        exit_code=completed.returncode,
        passed=passed,
        failed=failed,
        errors=errors,
        skipped=skipped,
        cases=cases,
        calls=calls,
        cost_usd=cost,
        blocked_reason=blocked,
        models=models,
        failures=failures,
    )


def run_baseline(
    *,
    repo_root: Path,
    baseline_ref: str,
    trials: int,
    generator_provider: str,
    generator_model: str,
    judge_provider: str,
    judge_model: str,
    direct_model: str,
    ceiling_usd: float | None,
    prices: dict[str, ModelPrice],
    out_dir: Path,
    timeout_seconds: int = 1800,
    suites: tuple[BaselineSuite, ...] = BASELINE_SUITES,
    prompt_source: PromptSourceName = "ref",
    gateway: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run every node for ``trials`` attempts and return the serialisable report.

    ``prompt_source="ref"`` measures the fixed baseline text (the old prompt is expected
    in the system message and the working text is forbidden). ``"working"`` measures the
    tree as it is, so the expectation flips: the new text must be present and the old one
    absent. Flipping it is what keeps the witness meaningful in both runs.

    Raises:
        WorktreeDirtyError: the run itself modified the repository — the artifact would
            then describe a tree that no longer matches the commit it names.
    """
    commit = resolve_commit(repo_root, baseline_ref)
    out_dir.mkdir(parents=True, exist_ok=True)
    ignore: tuple[str, ...] = ("evals/baselines",)
    try:
        ignore = (out_dir.relative_to(repo_root).as_posix(),)
    except ValueError:  # pragma: no cover - an out dir outside the repo cannot dirty it
        ignore = ()
    before = git_status(repo_root, ignore_prefixes=ignore)
    gateway_info: dict[str, Any] = dict(gateway or {})
    gateway_version = str(gateway_info.get("version") or "")
    suite_runs: list[SuiteRun] = []
    for suite in suites:
        old_source = blob_text(repo_root, commit, suite.prompt_path)
        working_source = (repo_root / suite.prompt_path).read_bytes()
        old_variant = variant_from_ref(
            repo_root,
            ref=commit,
            relative_path=suite.prompt_path,
            names=suite.prompt_names,
            label=commit,
        )
        working_variant = variant_from_working_tree(
            relative_path=suite.prompt_path,
            names=suite.prompt_names,
            label="working-tree",
        )
        expected: list[str] = []
        forbidden: list[str] = []
        for name in suite.prompt_names:
            old_value = old_variant.values[name]
            new_value = working_variant.values[name]
            if not isinstance(old_value, str) or not isinstance(new_value, str):
                continue
            markers = discriminating_markers(old_value, new_value)
            if markers is None:
                continue
            old_marker, new_marker = markers
            if prompt_source == "working":
                expected.append(new_marker)
                forbidden.append(old_marker)
            else:
                expected.append(old_marker)
                forbidden.append(new_marker)
        prompt_effect = "changed" if expected else "unchanged"
        loaded_source = working_source if prompt_source == "working" else old_source.encode("utf-8")
        suite_run = SuiteRun(
            suite_id=suite.suite_id,
            prompt_hash_old=hash_bytes(old_source.encode("utf-8")),
            prompt_hash_working=hash_bytes(working_source),
            prompt_hash_loaded=hash_bytes(loaded_source),
            prompt_effect=prompt_effect,
            prompt_source=prompt_source,
        )
        spec = RunSpec(
            suite_id=suite.suite_id,
            repo_root=str(repo_root),
            baseline_ref=commit,
            prompt_path=suite.prompt_path,
            prompt_names=suite.prompt_names,
            witness_expected=tuple(expected),
            witness_forbidden=tuple(forbidden),
            system_expected=tuple(expected),
            system_forbidden=tuple(forbidden),
            generator_provider=generator_provider,
            judge_provider=judge_provider,
            generator_model=generator_model,
            judge_model=judge_model,
            direct_model=direct_model,
            ceiling_usd=ceiling_usd,
            prices={
                model: {
                    "input_per_token": price.input_per_token,
                    "output_per_token": price.output_per_token,
                    "source": price.source,
                }
                for model, price in prices.items()
            },
            call_log="",
            summary_path="",
            prompt_source=prompt_source,
            prompt_sha256=hash_bytes(loaded_source),
            gateway_version=gateway_version,
        )
        for trial in range(trials):
            for node in suite.nodes:
                suite_run.nodes.append(
                    _run_node(
                        repo_root=repo_root,
                        spec=spec,
                        node=node,
                        trial=trial,
                        out_dir=out_dir,
                        timeout_seconds=timeout_seconds,
                    ),
                )
        suite_runs.append(suite_run)
    after = git_status(repo_root, ignore_prefixes=ignore)
    nodes_per_suite = {suite.suite_id: len(suite.nodes) for suite in suites}
    suite_payload = [suite.as_dict(trials=trials, expected_nodes=nodes_per_suite[suite.suite_id]) for suite in suite_runs]
    observed_models = sorted({model for suite in suite_runs for run in suite.nodes for model in run.models})
    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "baseline_ref": baseline_ref,
        "baseline_commit": commit,
        "prompt_source": prompt_source,
        "generator": {"provider": generator_provider, "model": generator_model},
        "judge": {"provider": judge_provider, "model": judge_model},
        "direct_model": direct_model,
        "observed_models": observed_models,
        "gateway": gateway_info,
        "ceiling_usd": ceiling_usd,
        "trials": trials,
        "suites": suite_payload,
        "spent_usd": sum(float(suite["cost_usd"]) for suite in suite_payload),
        "complete": all(bool(suite["complete"]) for suite in suite_payload),
        "incomplete_reasons": [reason for suite in suite_payload for reason in suite["incomplete_reasons"]],
        "worktree_clean_before": before,
        "worktree_clean_after": after,
        "worktree_unchanged": before == after,
    }
    if before != after:
        added = sorted(set(after) - set(before))
        removed = sorted(set(before) - set(after))
        msg = (
            "working tree changed during the run — the artifact would describe a tree that "
            f"no longer matches {commit}; added={added[:5]} removed={removed[:5]}"
        )
        raise WorktreeDirtyError(msg)
    return report


def variant_working_value(repo_root: Path, prompt_path: str, name: str) -> object:
    """Read one value from the working-tree prompt module (kept for script callers)."""
    del repo_root
    return variant_from_working_tree(relative_path=prompt_path, names=(name,), label="working-tree").values[name]


def render_plan(plan: RunPlan, *, ceiling_usd: float | None) -> str:
    """Dry-run table for the CLI (the format is the operator contract)."""
    lines = [
        f"baseline dry-run: trials={plan.trials}",
        "suite           cases  expected_calls  worst_calls  expected      worst        unpriced",
    ]
    for suite in plan.suites:
        expected = "UNPRICED" if suite.expected_usd is None else format_usd(suite.expected_usd)
        worst = "UNPRICED" if suite.worst_usd is None else format_usd(suite.worst_usd)
        lines.append(
            f"{suite.suite_id:<14} {suite.cases:>6}  {suite.expected_calls:>14}  {suite.worst_calls:>11}  "
            f"{expected:>12}  {worst:>12}  {', '.join(suite.unpriced_models) or '-'}",
        )
    expected_total = "UNPRICED" if plan.expected_usd is None else format_usd(plan.expected_usd)
    worst_total = "UNPRICED" if plan.worst_usd is None else format_usd(plan.worst_usd)
    ceiling = "none" if ceiling_usd is None else format_usd(ceiling_usd)
    lines.append(f"total: expected {expected_total}, worst {worst_total}, ceiling {ceiling}")
    problem = plan.ceiling_problem(ceiling_usd)
    if problem is not None:
        lines.append("REFUSED: " + problem)
    return "\n".join(lines)


__all__ = [
    "PLUGIN_MODULE",
    "SPEC_ENV",
    "NodeRun",
    "PromptSourceName",
    "RunSpec",
    "SuiteRun",
    "WorktreeDirtyError",
    "clear_stale_run_artifacts",
    "collect_case_count",
    "git_status",
    "plan_baseline",
    "render_plan",
    "run_baseline",
    "variant_working_value",
]
