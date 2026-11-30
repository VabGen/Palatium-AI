# scripts/run_live_baseline.py

r"""Measure the prompt hardening: live baseline from a fixed ref + the analyst/coder/ingestor A/B.

MASTER_PLAN §9. Two modes, one gate:

``--dry-run``
    Collects the same pytest nodes (no provider call) and prices the *worst* case, retries
    included. Prints the per-suite call count and cost table, then refuses with exit code 2
    when a model has no price or the plan does not fit ``--max-cost-usd``. Nothing is
    written, nothing is called.

live (no ``--dry-run``)
    ``--max-cost-usd`` is mandatory. Before any spend the runner proves the prompt swap
    reaches each suite's *system* message with a stub port (no provider call). Then the
    suite table runs through pytest with the hardening plugin (prompt variant from
    ``--baseline-ref``, or ``--prompt-source working`` for the tree as it stands) and the
    recording port. The command snapshots ``git status --porcelain`` before and after and
    aborts (exit 3) if the run itself changed the tree: the artifact names a commit, so it
    must describe the tree that commit produced.

``--compare A B``
    Print the metric table for two artifact directories (fixed ref vs working tree). A
    partial artifact is marked, and every mean shows the ``n`` it was computed over.

Exit codes: 0 measured, 1 gate failed (regression/blocked suite), 2 refused (price/ceiling),
3 worktree changed under the run, 4 the measurement itself could not be built,
5 measured but incomplete (some attempt produced no data — never silently averaged).

Usage:
  uv run python scripts/run_live_baseline.py --dry-run
  uv run python scripts/run_live_baseline.py --dry-run --max-cost-usd 2
      --price-override qwen-turbo=0.05,0.20
  uv run python scripts/run_live_baseline.py --max-cost-usd 2 --no-ab \
      --suite intent_classifier --suite contextualizer --suite memory_keeper
  uv run python scripts/run_live_baseline.py --compare evals/baselines/A evals/baselines/B
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dotenv import dotenv_values

from palatium_ai.application.agents.evals.hardening.ab import (
    AbPlan,
    agent_swap_report,
    plan_ab,
    render_plan as render_ab_plan,
    render_report as render_ab_report,
    run_ab,
)
from palatium_ai.application.agents.evals.hardening.baseline import (
    WorktreeDirtyError,
    git_status,
    plan_baseline,
    render_plan as render_baseline_plan,
    run_baseline,
)
from palatium_ai.application.agents.evals.hardening.compare import compare_reports, render_comparison
from palatium_ai.application.agents.evals.hardening.preflight import (
    SwapProof,
    has_probe,
    prove_suites,
    render_proofs,
)
from palatium_ai.application.agents.evals.hardening.pricing import (
    ModelPrice,
    format_usd,
    parse_price_overrides,
    resolve_price,
    write_price_report,
)
from palatium_ai.application.agents.evals.hardening.prompt_source import (
    PromptSourceError,
    find_repo_root,
    resolve_commit,
    run_git,
)
from palatium_ai.application.agents.evals.hardening.suites import BASELINE_SUITES, BaselineSuite, RunPlan
from palatium_ai.core.config import get_settings
from palatium_ai.infrastructure.llm.factory import LLMClientFactory

if TYPE_CHECKING:
    from collections.abc import Sequence

    from palatium_ai.application.agents.evals.hardening.ab import AgentAbReport
    from palatium_ai.domain.ports.llm import LLMPort

DEFAULT_BASELINE_REF = "e984631"
DEFAULT_AB_AGENTS: tuple[str, ...] = ("analyst", "coder", "text_ingestor")
OUT_ROOT = Path("evals") / "baselines"

EXIT_OK = 0
EXIT_GATE = 1
EXIT_REFUSED = 2
EXIT_DIRTY = 3
EXIT_UNBUILDABLE = 4
EXIT_INCOMPLETE = 5


def _load_env_file(path: Path) -> None:
    """Apply ``env/.env`` without overwriting what the shell already exports."""
    if not path.is_file():
        return
    for key, value in dotenv_values(path).items():
        stripped = (value or "").strip()
        if not stripped or os.environ.get(key, "").strip():
            continue
        os.environ[key] = stripped


def _select_suites(selected: Sequence[str]) -> tuple[BaselineSuite, ...]:
    known = {suite.suite_id for suite in BASELINE_SUITES}
    if not selected:
        return BASELINE_SUITES
    unknown = sorted(set(selected) - known)
    if unknown:
        msg = f"unknown suite(s): {', '.join(unknown)}; known: {', '.join(sorted(known))}"
        raise PromptSourceError(msg)
    wanted = set(selected)
    return tuple(suite for suite in BASELINE_SUITES if suite.suite_id in wanted)


def _resolve_prices(models: Sequence[str], overrides: dict[str, ModelPrice]) -> dict[str, ModelPrice | None]:
    """Price every model the plan touches; ``None`` stays ``None`` (never a silent 0.0)."""
    return {model: resolve_price(model, overrides=overrides) for model in dict.fromkeys(models)}


def _money(amount: float | None) -> str:
    return "UNPRICED" if amount is None else format_usd(amount)


def _combined_worst(baseline: RunPlan, ab: AbPlan | None) -> float | None:
    if baseline.worst_usd is None:
        return None
    if ab is None:
        return baseline.worst_usd
    if ab.worst_usd is None:
        return None
    return baseline.worst_usd + ab.worst_usd


def _combined_expected(baseline: RunPlan, ab: AbPlan | None) -> float | None:
    if baseline.expected_usd is None:
        return None
    if ab is None:
        return baseline.expected_usd
    if ab.expected_usd is None:
        return None
    return baseline.expected_usd + ab.expected_usd


def _blocking_problems(baseline: RunPlan, ab: AbPlan | None, ceiling: float | None) -> list[str]:
    problems: list[str] = []
    baseline_problem = baseline.ceiling_problem(ceiling)
    if baseline_problem is not None:
        problems.append("baseline: " + baseline_problem)
    if ab is not None:
        if ab.unpriced_models:
            problems.append("A/B: unpriced model(s): " + ", ".join(ab.unpriced_models))
        problems.extend("A/B: " + problem for problem in ab.problems)
    worst = _combined_worst(baseline, ab)
    if ceiling is not None and worst is not None and worst > ceiling + 1e-12:
        problems.append(
            f"combined worst-case {_money(worst)} exceeds --max-cost-usd {format_usd(ceiling)}",
        )
    return problems


def _print_plan(baseline: RunPlan, ab: AbPlan | None, ceiling: float | None) -> None:
    print(render_baseline_plan(baseline, ceiling_usd=ceiling))
    print()
    if ab is None:
        print("A/B: disabled (--no-ab), baseline suites only")
    else:
        print(render_ab_plan(ab))
    expected = _combined_expected(baseline, ab)
    worst = _combined_worst(baseline, ab)
    print(
        f"combined: expected {_money(expected)}, worst {_money(worst)}, "
        f"ceiling {'none' if ceiling is None else format_usd(ceiling)}",
    )


def _live_command(args: argparse.Namespace, ceiling: float | None) -> str:
    parts = [
        "uv run python scripts/run_live_baseline.py",
        f"--baseline-ref {args.baseline_ref}",
        f"--trials {args.trials}",
        f"--generator-provider {args.generator_provider}",
        f"--generator-model {args.generator_model}",
        f"--judge-provider {args.judge_provider}",
        f"--judge-model {args.judge_model}",
        f"--direct-model {args.direct_model}",
        f"--max-cost-usd {ceiling if ceiling is not None else '<required>'}",
    ]
    if args.prompt_source != "ref":
        parts.append(f"--prompt-source {args.prompt_source}")
    if args.price_override:
        parts.extend(f"--price-override {entry}" for entry in args.price_override)
    if args.suites:
        parts.extend(f"--suite {suite_id}" for suite_id in args.suites)
    if args.no_ab:
        parts.append("--no-ab")
    return " ".join(parts)


def _plan_ab_or_none(args: argparse.Namespace, repo_root: Path, prices: dict[str, ModelPrice | None]) -> AbPlan | None:
    """``--no-ab`` disables the A/B entirely, so its models never gate the plan."""
    if not args.ab_agents:
        return None
    return plan_ab(
        repo_root=repo_root,
        baseline_ref=args.baseline_ref,
        agents=args.ab_agents,
        trials=args.trials,
        generator_model=args.generator_model,
        prices=prices,
    )


def _swap_sites(args: argparse.Namespace, repo_root: Path) -> list[str]:
    """Enter and leave every swap without a provider call; a broken patch fails here, not live."""
    lines: list[str] = []
    if not args.ab_agents:
        return lines
    for agent_id in args.ab_agents:
        old_sites, new_sites = agent_swap_report(repo_root, agent_id=agent_id, baseline_ref=args.baseline_ref)
        lines.append(f"{agent_id}: {old_sites} binding(s) patched with the old text, {new_sites} with the new text")
    return lines


def _preflight(args: argparse.Namespace, repo_root: Path, suites: Sequence[BaselineSuite]) -> tuple[SwapProof, ...]:
    """Prove the swap reaches each suite's system prompt — free, and before any spend."""
    proofs = prove_suites(repo_root, suites, baseline_ref=args.baseline_ref, prompt_source=args.prompt_source)
    failed = [proof for proof in proofs if not proof.ok]
    if failed:
        detail = "; ".join(f"{proof.suite_id}: {proof.detail}" for proof in failed)
        msg = f"prompt swap did not reach the system message — {detail}"
        raise PromptSourceError(msg)
    return proofs


def _gateway_info(repo_root: Path, provider: str, model: str) -> dict[str, Any]:
    """What the gateway is, recorded so an old artifact stays interpretable.

    Three probes, cheapest first: the client library version, the unauthenticated
    ``/health/liveliness`` header (LiteLLM may or may not publish ``x-litellm-version``),
    and — only when the header is silent — the running container itself. Every field is
    best effort: a missing probe fills a ``*_source`` note, never aborts a run.
    """
    info: dict[str, Any] = {
        "provider": provider,
        "model": model,
        "base_url": None,
        "library": None,
        "version": None,
        "version_source": None,
        "server_image": None,
        "upstream_model": None,
        "reachable": None,
        "health_status": None,
    }
    try:
        from importlib.metadata import (
            PackageNotFoundError,
            version as package_version,
        )

        try:
            info["library"] = f"litellm {package_version('litellm')}"
        except PackageNotFoundError:
            info["library"] = None
    except Exception:  # noqa: BLE001 - reporting the version must never break a run
        info["library"] = None
    try:
        _load_env_file(repo_root / "env" / ".env")
        settings = get_settings()
        config = getattr(settings.llm, provider, None)
        base_url = config.get_base_url() if config is not None else None
        info["base_url"] = base_url
        if base_url:
            import httpx

            # ``/health`` is keyed and answers 401 without a virtual key; ``liveliness`` is
            # the one unauthenticated endpoint, so it is the default probe.
            response = httpx.get(f"{base_url.rstrip('/')}/health/liveliness", timeout=3.0)
            info["reachable"] = response.status_code == httpx.codes.OK
            info["health_status"] = response.status_code
            header_version = response.headers.get("x-litellm-version") or response.headers.get("x-litellm-version-id")
            if header_version:
                info["version"] = header_version
                info["version_source"] = "x-litellm-version header"
    except Exception as exc:  # noqa: BLE001 - a missing gateway must not abort the plan
        info["version_source"] = f"health probe unavailable: {exc}"
    if info["version"] is None:
        info.update(_docker_gateway_facts(model))
    return info


def _docker_output(args: Sequence[str], *, timeout: float) -> str | None:
    """``docker`` stdout, or ``None`` when the CLI is missing, slow, or refuses.

    A diagnostic probe must never be able to fail the run, and on a cold Windows daemon a
    single ``docker exec`` can take several seconds — so each call gets its own timeout and
    its own failure budget instead of dragging the whole fact set down with it.
    """
    docker = shutil.which("docker")
    if docker is None:
        return None
    try:
        result = subprocess.run(  # noqa: S603 - fixed argv, resolved executable, no shell
            [docker, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except OSError, subprocess.SubprocessError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _docker_gateway_facts(model: str) -> dict[str, Any]:
    """Ask the running LiteLLM container about itself; empty when Docker is not usable.

    The HTTP header is the preferred source; this is the fallback that still records *which*
    gateway produced the artifact (image digest, server-side package version, and the
    upstream model hidden behind a ``tier-*`` alias).
    """
    facts: dict[str, Any] = {}
    container = _docker_output(
        ["ps", "--filter", "label=com.docker.compose.service=litellm", "--format", "{{.Names}}"],
        timeout=10,
    )
    if container is None:
        return facts
    container = container.splitlines()[0].strip()
    facts["server_image"] = _docker_output(
        ["inspect", container, "--format", "{{.Config.Image}}"],
        timeout=10,
    )
    version = _docker_output(
        ["exec", container, "python", "-c", "import importlib.metadata as m; print(m.version('litellm'))"],
        timeout=20,
    )
    if version:
        facts["version"] = version
        facts["version_source"] = f"docker exec {container}: litellm package version"
    # LiteLLM maps an alias ``tier-small`` to ``TIER_SMALL_MODEL`` — the ``tier-`` prefix is
    # the routing namespace, not part of the key.
    tier = model.removeprefix("tier-")
    alias = f"TIER_{tier.replace('-', '_').upper()}_MODEL"
    upstream = _docker_output(["exec", container, "printenv", alias], timeout=15)
    if upstream:
        facts["upstream_model"] = upstream
    return facts


def _plan_models(args: argparse.Namespace, suites: Sequence[BaselineSuite]) -> tuple[str, ...]:
    """Models whose price this specific plan needs — nothing else can block it."""
    used = {args.generator_model}
    for suite in suites:
        for node in suite.nodes:
            if node.judge_calls_per_case:
                used.add(args.judge_model)
            if node.direct_calls_per_case:
                used.add(args.direct_model)
    return tuple(sorted(used))


def _dry_run(args: argparse.Namespace, repo_root: Path, prices: dict[str, ModelPrice | None]) -> int:
    suites = _select_suites(args.suites)
    baseline = plan_baseline(
        repo_root=repo_root,
        baseline_ref=args.baseline_ref,
        trials=args.trials,
        generator_model=args.generator_model,
        judge_model=args.judge_model,
        direct_model=args.direct_model,
        prices=prices,
        suites=suites,
    )
    ab = _plan_ab_or_none(args, repo_root, prices)
    used = _plan_models(args, suites)
    used_priced = [f"{name}={price.source}" for name in used if (price := prices.get(name)) is not None]
    print("dry-run prices: " + (", ".join(used_priced) or "-"))
    ignored = [name for name, price in prices.items() if price is None and name not in used]
    if ignored:
        print("not used by this plan, so no price needed: " + ", ".join(ignored))
    print()
    _print_plan(baseline, ab, args.max_cost_usd)
    print()
    print("live command (nothing was executed):")
    print("  " + _live_command(args, args.max_cost_usd))
    print()
    sites = _swap_sites(args, repo_root)
    if sites:
        print("swap sites verified (entered and left without a provider call):")
        for line in sites:
            print("  " + line)
    proofs = prove_suites(
        repo_root,
        tuple(suite for suite in suites if has_probe(suite.suite_id)),
        baseline_ref=args.baseline_ref,
        prompt_source=args.prompt_source,
    )
    unprobed = [suite.suite_id for suite in suites if not has_probe(suite.suite_id)]
    print(render_proofs(proofs))
    if unprobed:
        print("NOT PROBED (no system-witness probe; a live run refuses these): " + ", ".join(unprobed))
    problems = _blocking_problems(baseline, ab, args.max_cost_usd)
    if problems:
        print()
        for problem in problems:
            print("REFUSED: " + problem)
        return EXIT_REFUSED
    print()
    print("dry-run: plan is affordable and every model is priced")
    return EXIT_OK


def _write_meta(
    *,
    out_dir: Path,
    args: argparse.Namespace,
    repo_root: Path,
    commit: str,
    baseline: RunPlan,
    ab: AbPlan | None,
    prices: dict[str, ModelPrice | None],
    proofs: Sequence[dict[str, Any]],
    gateway: dict[str, Any],
    report: dict[str, Any] | None = None,
) -> None:
    """The artifact's self-description: what was loaded, what answered, and whether it is complete."""
    ignore = (out_dir.relative_to(repo_root).as_posix(),) if out_dir.is_relative_to(repo_root) else ()
    status = git_status(repo_root, ignore_prefixes=ignore)
    head = run_git(repo_root, "rev-parse", "HEAD").strip()
    payload: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "artifact_version": 2,
        "repo_root": str(repo_root),
        "baseline_ref": args.baseline_ref,
        "baseline_commit": commit,
        "git_head": head,
        "git_dirty": bool(status),
        "git_status": list(status),
        "prompt_source": args.prompt_source,
        "trials": args.trials,
        "generator": {"provider": args.generator_provider, "model": args.generator_model},
        "judge": {"provider": args.judge_provider, "model": args.judge_model},
        "direct_model": args.direct_model,
        "gateway": gateway,
        "ceiling_usd": args.max_cost_usd,
        "suites": [suite.suite_id for suite in _select_suites(args.suites)],
        "ab_agents": list(args.ab_agents),
        "baseline_plan_worst_usd": baseline.worst_usd,
        "ab_plan_worst_usd": None if ab is None else ab.worst_usd,
        "plan_worst_usd": _combined_worst(baseline, ab),
        "price_overrides": args.price_override,
        "preflight": list(proofs),
    }
    if report is not None:
        payload["observed_models"] = report.get("observed_models", [])
        payload["complete"] = report.get("complete", False)
        payload["incomplete_reasons"] = report.get("incomplete_reasons", [])
        payload["spent_usd"] = report.get("spent_usd", 0.0)
        payload["prompt_hashes"] = [
            {
                "suite_id": suite["suite_id"],
                "prompt_hash_old": suite["prompt_hash_old"],
                "prompt_hash_working": suite["prompt_hash_working"],
                "prompt_hash_loaded": suite["prompt_hash_loaded"],
                "prompt_effect": suite["prompt_effect"],
                "prompt_source": suite["prompt_source"],
            }
            for suite in report.get("suites", ())
        ]
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "meta.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    write_price_report(out_dir / "prices.json", prices)


def _summary_markdown(report: dict[str, Any], ab_reports: Sequence[AgentAbReport], ceiling: float | None) -> str:
    """Short operator summary: cost, verdicts, and every case that did not pass."""
    lines = [
        "# Live prompt baseline",
        "",
        f"- baseline commit: `{report['baseline_commit']}` ({report['baseline_ref']})",
        f"- prompt source: `{report.get('prompt_source', 'ref')}`",
        f"- trials: {report['trials']}",
        f"- generator: {report['generator']['provider']}/{report['generator']['model']}",
        f"- observed models (from provider responses): {', '.join(report.get('observed_models', ())) or '-'}",
        (
            f"- gateway: {report.get('gateway', {}).get('library') or 'unknown'} at "
            f"{report.get('gateway', {}).get('base_url') or '-'}"
            f" (version {report.get('gateway', {}).get('version') or 'not reported'})"
        ),
        f"- judge: {report['judge']['provider']}/{report['judge']['model']}",
        f"- ceiling: {'none' if ceiling is None else format_usd(ceiling)}",
        f"- spent: {format_usd(float(report['spent_usd']))}",
        f"- complete: {report.get('complete', False)}",
        f"- working tree unchanged: {report['worktree_unchanged']}",
        "",
        "## Baseline suites",
        "",
        "| suite | pass mean | std | trials measured | calls | cost | blocked |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for suite in report["suites"]:
        blocked = ", ".join(suite["blocked_reasons"]) or "-"
        lines.append(
            f"| {suite['suite_id']} | {float(suite['pass_rate_mean']):.2f} | "
            f"{float(suite['pass_rate_std']):.2f} | {int(suite['trials_measured'])}/{int(suite['trials_requested'])} | "
            f"{int(suite['calls'])} | {format_usd(float(suite['cost_usd']))} | {blocked} |",
        )
    if report.get("incomplete_reasons"):
        lines.extend(["", "## Incomplete attempts (not averaged)", ""])
        lines.extend(f"- {reason}" for reason in report["incomplete_reasons"])
    lines.extend(["", "## A/B (decision on common metrics only)", ""])
    if not ab_reports:
        lines.append("- disabled (--no-ab): baseline suites only")
    for ab_report in ab_reports:
        decision = ab_report.decision
        lines.append(
            f"- **{ab_report.agent_id}**: {decision.verdict} — common "
            f"{decision.old:.2f} → {decision.new:.2f} (delta {decision.delta:+.2f}, tol {decision.tolerance:.2f}); "
            f"new-contract delta {decision.new_contract_delta if decision.new_contract_delta is not None else 'n/a'} "
            "(report only)",
        )
    failed: list[str] = []
    for suite in report["suites"]:
        for trial in suite["trials"]:
            failed.extend(f"{suite['suite_id']} t{trial['trial']}: {name}" for name in trial["failed_cases"])
    lines.extend(["", "## Failed cases", ""])
    lines.extend([f"- {item}" for item in failed] or ["- none"])
    return "\n".join(lines) + "\n"


def _report_path(raw: str) -> Path:
    path = Path(raw)
    return path / "report.json" if path.is_dir() else path


def _compare(paths: Sequence[str]) -> int:
    """Print the fixed-ref vs working-tree table; refuse to compare a missing artifact."""
    loaded: list[dict[str, Any]] = []
    for raw in paths:
        path = _report_path(raw)
        if not path.is_file():
            print(f"REFUSED: no report at {path}", file=sys.stderr)
            return EXIT_UNBUILDABLE
        loaded.append(json.loads(path.read_text(encoding="utf-8")))
    baseline, working = loaded
    rows = compare_reports(baseline, working)
    base_label = f"{baseline.get('baseline_ref', 'baseline')} [{baseline.get('prompt_source', 'ref')}]"
    work_label = f"{working.get('baseline_ref', 'working')} [{working.get('prompt_source', 'ref')}]"
    print(render_comparison(rows, baseline_label=base_label, working_label=work_label))
    if not baseline.get("complete", True) or not working.get("complete", True):
        print()
        print("ARTIFACT INCOMPLETE: at least one side did not measure every trial (marked *).", file=sys.stderr)
        return EXIT_INCOMPLETE
    return EXIT_OK


def _live(
    args: argparse.Namespace,
    repo_root: Path,
    prices: dict[str, ModelPrice | None],
    out_dir: Path,
) -> int:
    if args.max_cost_usd is None:
        print("REFUSED: --max-cost-usd is required for a live run (fail-closed)", file=sys.stderr)
        return EXIT_REFUSED
    suites = _select_suites(args.suites)
    baseline = plan_baseline(
        repo_root=repo_root,
        baseline_ref=args.baseline_ref,
        trials=args.trials,
        generator_model=args.generator_model,
        judge_model=args.judge_model,
        direct_model=args.direct_model,
        prices=prices,
        suites=suites,
    )
    ab = _plan_ab_or_none(args, repo_root, prices)
    _print_plan(baseline, ab, args.max_cost_usd)
    problems = _blocking_problems(baseline, ab, args.max_cost_usd)
    if problems:
        for problem in problems:
            print("REFUSED: " + problem, file=sys.stderr)
        return EXIT_REFUSED

    commit = resolve_commit(repo_root, args.baseline_ref)
    ignore = (out_dir.relative_to(repo_root).as_posix(),) if out_dir.is_relative_to(repo_root) else ()
    before = git_status(repo_root, ignore_prefixes=ignore)
    # Free, and before the first paid call: a swap that misses the system prompt would
    # otherwise be discovered only after the money is gone.
    proofs = _preflight(args, repo_root, suites)
    print(render_proofs(proofs))
    gateway = _gateway_info(repo_root, args.generator_provider, args.generator_model)
    priced = {name: price for name, price in prices.items() if price is not None}
    try:
        report = run_baseline(
            repo_root=repo_root,
            baseline_ref=args.baseline_ref,
            trials=args.trials,
            generator_provider=args.generator_provider,
            generator_model=args.generator_model,
            judge_provider=args.judge_provider,
            judge_model=args.judge_model,
            direct_model=args.direct_model,
            ceiling_usd=args.max_cost_usd,
            prices=priced,
            out_dir=out_dir,
            suites=suites,
            prompt_source=args.prompt_source,
            gateway=gateway,
        )
    except WorktreeDirtyError as exc:
        print(f"ABORT: {exc}", file=sys.stderr)
        return EXIT_DIRTY
    except PromptSourceError as exc:
        print(f"ABORT: cannot build the baseline: {exc}", file=sys.stderr)
        return EXIT_UNBUILDABLE

    remaining = max(0.0, args.max_cost_usd - float(report["spent_usd"]))
    ab_reports: list[AgentAbReport] = []
    if args.ab_agents:
        _load_env_file(repo_root / "env" / ".env")
        settings = get_settings()
        factory = LLMClientFactory(settings)

        def make_llm() -> LLMPort:
            return factory.get_client(args.generator_provider)

        try:
            ab_reports = list(
                asyncio.run(
                    run_ab(
                        repo_root=repo_root,
                        baseline_ref=args.baseline_ref,
                        agents=args.ab_agents,
                        trials=args.trials,
                        generator_model=args.generator_model,
                        make_llm=make_llm,
                        ceiling_usd=remaining,
                        overrides=priced,
                        call_log=out_dir / "ab_calls.jsonl",
                    ),
                ),
            )
        except (PromptSourceError, WorktreeDirtyError) as exc:
            print(f"ABORT: {exc}", file=sys.stderr)
            return EXIT_UNBUILDABLE
        except RuntimeError as exc:  # CostCeilingExceededError and provider-chain failures
            print(f"ABORT: A/B stopped: {exc}", file=sys.stderr)
            return EXIT_REFUSED

    after = git_status(repo_root, ignore_prefixes=ignore)
    report = {
        **report,
        "ab": [_ab_payload(item) for item in ab_reports],
        "worktree_clean_before": before,
        "worktree_clean_after": after,
        "worktree_unchanged": before == after,
    }
    (out_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    _write_meta(
        out_dir=out_dir,
        args=args,
        repo_root=repo_root,
        commit=commit,
        baseline=baseline,
        ab=ab,
        prices=prices,
        proofs=[proof.as_dict() for proof in proofs],
        gateway=gateway,
        report=report,
    )
    (out_dir / "SUMMARY.md").write_text(_summary_markdown(report, ab_reports, args.max_cost_usd), encoding="utf-8")
    print()
    for ab_report in ab_reports:
        print(render_ab_report(ab_report))
    print()
    print(f"spent {format_usd(float(report['spent_usd']))} of {format_usd(args.max_cost_usd)}; artifacts in {out_dir}")
    if before != after:
        print("ABORT: the run changed the working tree — the artifact is void", file=sys.stderr)
        return EXIT_DIRTY
    incomplete = [reason for reason in report.get("incomplete_reasons", ())]
    if incomplete:
        print("ARTIFACT INCOMPLETE — the mean covers measured trials only:", file=sys.stderr)
        for reason in incomplete:
            print("  " + reason, file=sys.stderr)
    blocked = [suite["suite_id"] for suite in report["suites"] if suite["blocked_reasons"]]
    regressed = [item.agent_id for item in ab_reports if item.decision.verdict != "not_worse"]
    if blocked or regressed:
        print(f"GATE FAILED: blocked suites={blocked or '-'} not_worse failures={regressed or '-'}", file=sys.stderr)
        return EXIT_GATE
    if not report.get("complete", True):
        return EXIT_INCOMPLETE
    return EXIT_OK


def _ab_payload(report: AgentAbReport) -> dict[str, Any]:
    decision = report.decision
    return {
        "agent_id": report.agent_id,
        "cases": report.cases,
        "cost_usd": report.cost_usd,
        "verdict": decision.verdict,
        "metric": decision.metric,
        "common_old": decision.old,
        "common_new": decision.new,
        "delta": decision.delta,
        "tolerance": decision.tolerance,
        "new_contract_delta": decision.new_contract_delta,
        "variants": {
            label: {
                "prompt_sha256": variant.prompt_sha256,
                "llm_calls": variant.llm_calls,
                "common_pass_rate": variant.common_pass_rate,
                "new_contract_pass_rate": variant.new_contract_pass_rate,
                "metrics": {
                    name: {"mean": summary.mean, "std": summary.std, "n": summary.n} for name, summary in variant.metrics.items()
                },
            }
            for label, variant in report.variants.items()
        },
        "per_case": report.per_case,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--baseline-ref", default=DEFAULT_BASELINE_REF, help="git ref measured as the old text")
    parser.add_argument(
        "--prompt-source",
        choices=("ref", "working"),
        default="ref",
        help="load the prompt from --baseline-ref (default) or from the working tree",
    )
    parser.add_argument(
        "--compare",
        nargs=2,
        metavar=("BASELINE", "WORKING"),
        default=None,
        help="print the metric table for two artifact directories (each with report.json)",
    )
    parser.add_argument("--trials", type=int, default=3, help="attempts per case (default 3)")
    parser.add_argument("--dry-run", action="store_true", help="count and price the plan; call nothing")
    parser.add_argument("--max-cost-usd", type=float, default=None, help="hard ceiling; required for a live run")
    parser.add_argument("--generator-provider", default="gateway")
    parser.add_argument("--generator-model", default="tier-small")
    parser.add_argument("--judge-provider", default="qwen")
    parser.add_argument("--judge-model", default="qwen-turbo")
    parser.add_argument(
        "--direct-model",
        default="generative-model",
        help="model the Formatter smoke builds itself (its own LiteLLMAdapter)",
    )
    parser.add_argument(
        "--price-override",
        action="append",
        default=[],
        metavar="MODEL=IN_PER_1M,OUT_PER_1M",
        help="operator-stated price for a model no table knows (repeatable)",
    )
    parser.add_argument("--suite", dest="suites", action="append", default=[], help="baseline suite id (repeatable)")
    parser.add_argument("--ab-agent", dest="ab_agents", action="append", default=[], help="A/B agent id (repeatable)")
    parser.add_argument(
        "--no-ab",
        action="store_true",
        help="skip the A/B entirely (baseline suites only); its models stop gating the plan",
    )
    parser.add_argument("--out-dir", default=None, help="artifact directory (live only)")
    parser.add_argument("--env-file", default="env/.env", help="dotenv file loaded before a live run")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point; the exit code is the operator contract (see module docstring)."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    args.ab_agents = () if args.no_ab else (tuple(args.ab_agents) or DEFAULT_AB_AGENTS)
    args.price_override = [str(entry) for entry in (args.price_override or [])]
    if args.compare:
        return _compare([str(item) for item in args.compare])
    try:
        overrides = parse_price_overrides(tuple(args.price_override))
    except ValueError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    repo_root = find_repo_root(Path.cwd())
    if args.trials < 1:
        print("REFUSED: --trials must be >= 1", file=sys.stderr)
        return EXIT_REFUSED
    prices = _resolve_prices((args.generator_model, args.judge_model, args.direct_model), overrides)
    try:
        if args.dry_run:
            return _dry_run(args, repo_root, prices)
        _load_env_file(repo_root / args.env_file)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        out_dir = Path(args.out_dir) if args.out_dir else OUT_ROOT / f"live-{stamp}"
        if not out_dir.is_absolute():
            out_dir = repo_root / out_dir
        return _live(args, repo_root, prices, out_dir)
    except PromptSourceError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return EXIT_UNBUILDABLE


if __name__ == "__main__":
    raise SystemExit(main())
