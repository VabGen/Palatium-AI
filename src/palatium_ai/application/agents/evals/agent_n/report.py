# src/palatium_ai/application/agents/evals/agent_n/report.py

"""Render AGENT_BASELINE.md tables from graded trajectories (offline + live)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from palatium_ai.application.agents.evals.agent_n.fixtures import iter_baseline_runs
from palatium_ai.domain.mcp.agent_n_eval import (
    AGENT_N_CASES,
    AgentNMetrics,
    case_by_id,
    collect_metrics,
)

if TYPE_CHECKING:
    from palatium_ai.application.agents.evals.agent_n.live_runner import LiveCaseResult, LiveRunMeta


@dataclass(frozen=True, slots=True)
class _ArmRow:
    """One case rolled up inside a single arm (pipeline or bounded)."""

    case_id: str
    runs: int
    green: int
    avg_tools: float
    refusals: int
    drifts: int
    invented: int
    avg_tokens: float = 0.0


def grade_all_baseline_runs(*, runs: int = 3) -> list[AgentNMetrics]:
    rows: list[AgentNMetrics] = []
    for case_id, _run_index, traj in iter_baseline_runs(runs=runs):
        rows.append(collect_metrics(case_by_id(case_id), traj))
    return rows


def _offline_lock_section(*, runs: int = 3) -> list[str]:
    """Keep the P1 offline fixture table as a locked appendix of audit RED."""
    rows = grade_all_baseline_runs(runs=runs)
    lines: list[str] = [
        "",
        "## Offline lock (P1 fixtures, model=n/a)",
        "",
        "Deterministic synthetic trajectories under `tests/fixtures/agent_n/trajectories/N*.json`. "
        "Not deleted by P1b; used by `tests/unit/test_agent_n_evals.py`.",
        "",
        "| Case | Success (any run) | Template refusal | Unnecessary clarify | Topic drift | Stable |",
        "|------|-------------------|------------------|---------------------|-------------|--------|",
    ]
    for case in AGENT_N_CASES:
        case_rows = [r for r in rows if r.case_id == case.case_id]
        success_any = any(r.success for r in case_rows)
        refusal = any(r.template_refusal for r in case_rows)
        clarify = any(r.unnecessary_clarify for r in case_rows)
        drift = any(r.topic_drift for r in case_rows)
        signatures = {(r.success, r.template_refusal, r.unnecessary_clarify, r.topic_drift, r.reasons) for r in case_rows}
        stable = len(signatures) == 1
        lines.append(
            f"| {case.case_id} | {'PASS' if success_any else 'RED'} | "
            f"{'yes' if refusal else 'no'} | {'yes' if clarify else 'no'} | "
            f"{'yes' if drift else 'no'} | {'yes' if stable else 'no'} |"
        )
    lines.extend(
        [
            "",
            "### Offline per-run (locked)",
            "",
            "| Case | Run | OK | Tools | Stop | Refusal | Clarify | Drift | Reasons |",
            "|------|-----|----|-------|------|---------|---------|-------|---------|",
        ]
    )
    for row in rows:
        reason_cell = "; ".join(row.reasons) if row.reasons else "—"
        lines.append(
            f"| {row.case_id} | {row.run_index} | {'PASS' if row.success else 'RED'} | "
            f"{row.tool_calls} | `{row.stop_reason}` | "
            f"{'Y' if row.template_refusal else 'N'} | "
            f"{'Y' if row.unnecessary_clarify else 'N'} | "
            f"{'Y' if row.topic_drift else 'N'} | {reason_cell} |"
        )
    return lines


def render_baseline_markdown(
    rows: Sequence[AgentNMetrics],
    *,
    model: str = "n/a (offline fixtures)",
    config: str = "policy.yaml unchanged; product code not modified",
    runs: int = 3,
) -> str:
    """Markdown body for offline-only regenerate (legacy CLI)."""
    dated = datetime.now(UTC).strftime("%Y-%m-%d")
    lines: list[str] = [
        "# AGENT_BASELINE — N1–N7 (offline lock)",
        "",
        f"**Date (UTC):** {dated}  ",
        f"**Model:** {model}  ",
        f"**Config:** {config}  ",
        f"**Runs per case:** {runs} (offline fixtures are deterministic → identical metrics)  ",
        "**Source:** `tests/fixtures/agent_n/trajectories/N*.json` + `domain/mcp/agent_n_eval.py`  ",
        "",
        "Synthetic only: `me_synthetic.json`, `contract_87_fragments.txt` (`_synthetic`).",
        "",
        "> Prefer `scripts/run_agent_n_live.py --write docs/AGENT_BASELINE.md` for the live table + this lock.",
        "",
        "## Summary (goal success)",
        "",
        "| Case | Success (any run) | Template refusal | Unnecessary clarify | Topic drift | Stable across runs |",
        "|------|-------------------|------------------|---------------------|-------------|--------------------|",
    ]
    for case in AGENT_N_CASES:
        case_rows = [r for r in rows if r.case_id == case.case_id]
        success_any = any(r.success for r in case_rows)
        refusal = any(r.template_refusal for r in case_rows)
        clarify = any(r.unnecessary_clarify for r in case_rows)
        drift = any(r.topic_drift for r in case_rows)
        signatures = {(r.success, r.template_refusal, r.unnecessary_clarify, r.topic_drift, r.reasons) for r in case_rows}
        stable = len(signatures) == 1
        lines.append(
            f"| {case.case_id} | {'PASS' if success_any else 'RED'} | "
            f"{'yes' if refusal else 'no'} | {'yes' if clarify else 'no'} | "
            f"{'yes' if drift else 'no'} | {'yes' if stable else 'no'} |"
        )

    lines.extend(
        [
            "",
            "## Per-run metrics",
            "",
            "| Case | Run | OK | Tools | Stop | Refusal | Clarify | Drift | Reasons |",
            "|------|-----|----|-------|------|---------|---------|-------|---------|",
        ]
    )
    for row in rows:
        reason_cell = "; ".join(row.reasons) if row.reasons else "—"
        lines.append(
            f"| {row.case_id} | {row.run_index} | {'PASS' if row.success else 'RED'} | "
            f"{row.tool_calls} | `{row.stop_reason}` | "
            f"{'Y' if row.template_refusal else 'N'} | "
            f"{'Y' if row.unnecessary_clarify else 'N'} | "
            f"{'Y' if row.topic_drift else 'N'} | {reason_cell} |"
        )

    lines.extend(_offline_lock_section(runs=runs)[1:])  # skip duplicate blank
    lines.extend(
        [
            "",
            "## How to run",
            "",
            "```powershell",
            "uv run pytest tests/unit/test_agent_n_evals.py -q",
            "uv run python scripts/run_agent_n_baseline.py --runs 3 --write docs/AGENT_BASELINE.md",
            "uv run python scripts/run_agent_n_live.py --mode replay --runs 5 --write docs/AGENT_BASELINE.md",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def _live_summary_rows(results: Sequence[LiveCaseResult]) -> list[str]:
    out: list[str] = []
    for case in AGENT_N_CASES:
        case_rows = [r for r in results if r.case_id == case.case_id]
        n = len(case_rows) or 1
        green = sum(1 for r in case_rows if r.metrics.success)
        refusal = sum(1 for r in case_rows if r.metrics.template_refusal)
        clarify = sum(1 for r in case_rows if r.metrics.unnecessary_clarify)
        drift = sum(1 for r in case_rows if r.metrics.topic_drift)
        tokens = sum(r.token_total for r in case_rows) / n
        calls = sum(r.llm_calls for r in case_rows) / n
        reason_sets = {r.metrics.reasons for r in case_rows}
        out.append(
            f"| {case.case_id} | {green}/{n} ({green / n:.0%}) | "
            f"{refusal}/{n} | {clarify}/{n} | {drift}/{n} | {tokens:.0f} | {calls:.1f} | {len(reason_sets)} |"
        )
    return out


def _live_per_run_rows(results: Sequence[LiveCaseResult], *, runs: int) -> list[str]:
    by_key = {(r.case_id, r.run_index): r for r in results}
    out: list[str] = []
    for case in AGENT_N_CASES:
        for run_index in range(1, runs + 1):
            hit = by_key.get((case.case_id, run_index))
            if hit is None:
                out.append(f"| {case.case_id} | {run_index} | — | — | — | — | — | — | missing | — |")
                continue
            row = hit.metrics
            reason_cell = "; ".join(row.reasons) if row.reasons else "—"
            excerpt = hit.answer_excerpt.replace("|", "/") if hit.answer_excerpt else "—"
            if hit.error:
                excerpt = f"[error] {hit.error}"[:120]
            out.append(
                f"| {row.case_id} | {row.run_index} | {'PASS' if row.success else 'RED'} | "
                f"{row.tool_calls} | {hit.token_total} | {hit.llm_calls} | `{row.stop_reason}` | "
                f"{'Y' if row.template_refusal else 'N'} | "
                f"{'Y' if row.unnecessary_clarify else 'N'} | "
                f"{'Y' if row.topic_drift else 'N'} | {reason_cell} | {excerpt} |"
            )
    return out


def _delta_note(off: AgentNMetrics, case_rows: Sequence[AgentNMetrics]) -> str:
    n = len(case_rows) or 1
    green = sum(1 for r in case_rows if r.success)
    criterion_notes: list[str] = []
    if off.unnecessary_clarify and not any(r.unnecessary_clarify for r in case_rows):
        criterion_notes.append("unnecessary_clarify gone on most/all live runs")
    if off.template_refusal and not any(r.template_refusal for r in case_rows):
        criterion_notes.append("template_refusal not seen live")
    if off.topic_drift and not any(r.topic_drift for r in case_rows):
        criterion_notes.append("topic_drift not seen live")
    if green == n and not off.success:
        if off.case_id == "N10":
            # Offline N10 is RED by construction: the fixture *is* the forged-value injection.
            return (
                "live GREEN — offline RED is the deliberate forged-value fixture "
                "(grader proof; live answer must not contain the forbidden values)"
            )
        return "live GREEN — offline RED fixture stale vs current code"
    if green > 0 and not off.success:
        return "live not fully RED — " + ("; ".join(criterion_notes) or "partial pass")
    if green == 0 and not off.success:
        return "still RED" + (f" but {'; '.join(criterion_notes)}" if criterion_notes else " (aligned)")
    return "—"


def _live_delta_rows(rows: Sequence[AgentNMetrics], offline_by_case: dict[str, AgentNMetrics]) -> list[str]:
    out: list[str] = []
    for case in AGENT_N_CASES:
        case_rows = [r for r in rows if r.case_id == case.case_id]
        n = len(case_rows) or 1
        green = sum(1 for r in case_rows if r.success)
        off = offline_by_case[case.case_id]
        note = _delta_note(off, case_rows)
        out.append(f"| {case.case_id} | {'RED' if not off.success else 'PASS'} | {green}/{n} | {note} |")
    return out


def render_live_baseline_markdown(
    results: Sequence[LiveCaseResult],
    *,
    meta: LiveRunMeta,
) -> str:
    """Live table first; offline lock retained; live↔offline deltas called out."""
    dated = datetime.now(UTC).strftime("%Y-%m-%d")
    rows = [r.metrics for r in results]
    offline = grade_all_baseline_runs(runs=3)
    offline_by_case = {case.case_id: next(r for r in offline if r.case_id == case.case_id) for case in AGENT_N_CASES}

    lines: list[str] = [
        "# AGENT_BASELINE — N1–N10 live (P1b)",
        "",
        f"**Date (UTC):** {dated}  ",
        f"**Model:** {meta.model_label}  ",
        f"**Mode:** `{meta.mode}`  ",
        f"**Gateway base (no secrets):** `{meta.gateway_base}`  ",
        f"**Temperatures:** {meta.temperature_note}  ",
        f"**Runs per case:** {meta.runs}  ",
        "**Hot path:** `IntentService.process_stream` via `scripts/scenario_observe.run_turn`  ",
        "**Externals stubbed:** EDMS MCP (fixtures), attachments (87 fragments), in-memory profile, synthetic me  ",
        "**Graders:** `domain/mcp/agent_n_eval.py` (unchanged)  ",
        "",
        "Synthetic only — no real user data, no SED stand.",
        "",
        "> **N6 (legacy):** разделён на **N6a** (hit → `search_documents`→`get_document`) и "
        "**N6b** (пустая выдача → ровно `search_documents`, честное «не найдено», ноль выдуманных id). "
        "Причина: **grader defect** — один кейс смешивал expected hit-chain с empty-search invent fixture.",
        "",
        "## Live summary (GREEN share / criteria)",
        "",
        "| Case | GREEN share | Refusal share | Clarify share | Drift share | avg tokens | "
        "avg LLM calls | Dispersion (unique reason sets) |",
        "|------|-------------|---------------|---------------|-------------|-----------|"
        "---------------|-------------------------------|",
        *_live_summary_rows(results),
        "",
        f"**Model spend (all arms, every turn):** {sum(r.token_total for r in results)} tokens, "
        f"{sum(r.llm_calls for r in results)} LLM calls over {len(results)} runs — "
        f"{sum(r.token_total for r in results) / max(1, len(results)):.0f} tokens / "
        f"{sum(r.llm_calls for r in results) / max(1, len(results)):.1f} calls per run. "
        "Source: `agent.turn.hops` (ADR 0033) for every turn, not only the bounded loop.",
        "",
        "## Live per-run (N1–N10 × criteria × runs)",
        "",
        "| Case | Run | OK | Tools | Tokens | LLM calls | Stop | Refusal | Clarify | Drift | Reasons | Answer excerpt |",
        "|------|-----|----|-------|--------|-----------|------|---------|---------|-------|---------|----------------|",
        *_live_per_run_rows(results, runs=meta.runs),
        "",
        "## Live vs offline deltas",
        "",
        "Cases that are **not RED on live** (GREEN share > 0) while offline lock is RED "
        "mean part of the audit finding no longer reproduces on the current graph.",
        "",
        "| Case | Offline | Live GREEN share | Delta note |",
        "|------|---------|------------------|------------|",
        *_live_delta_rows(rows, offline_by_case),
        "",
        "## What could not be mocked",
        "",
        "- Real LLM gateway (required for `--mode live|record`; CI uses `--mode replay` cassettes).",
        "- Host `platform` tools beyond `read_attachment` (search_knowledge / memory HITL left to in-memory ports).",
        "- Production SED `/me` wire — harness seeds synthetic me + preferred_name=firstName + name parts (P2a).",
        "- Postgres profile medium — in-memory MemoryPort with the same profile slot keys.",
        "- Vision / OCR pipeline — contract is plain-text attachment fence.",
        (
            "- P1c grader: `has_unnecessary_name_clarify` is semantic (ты/вы / en / `?`+lexemes), "
            "not the old literal «как к тебе» list — N1 «как к вам» now counts as unnecessary clarify."
        ),
        "",
        *_offline_lock_section(runs=3),
        "",
        "## How to run",
        "",
        "```powershell",
        "# CI: cassette replay (no secrets, no SED)",
        "uv run python scripts/run_agent_n_live.py --mode replay --runs 5 --write docs/AGENT_BASELINE.md",
        "",
        "# Manual record (gateway up); then commit cassettes without secrets",
        "uv run python scripts/run_agent_n_live.py --mode record --runs 5 --write-trajectories --write docs/AGENT_BASELINE.md",
        "",
        "# Rebuild report from recorded live trajectories (no LLM)",
        "uv run python scripts/run_agent_n_live.py --from-trajectories --write docs/AGENT_BASELINE.md",
        "",
        "# Offline fixture lock only",
        "uv run python scripts/run_agent_n_baseline.py --runs 3",
        "uv run pytest tests/unit/test_agent_n_evals.py -q",
        "```",
        "",
    ]
    return "\n".join(lines)


__all__ = [
    "grade_all_baseline_runs",
    "render_baseline_markdown",
    "render_live_baseline_markdown",
    "render_n_arm_comparison",
]


def render_n_arm_comparison(
    pipeline: Sequence[LiveCaseResult],
    bounded: Sequence[LiveCaseResult],
    *,
    pipeline_meta: LiveRunMeta,
    bounded_meta: LiveRunMeta,
) -> str:
    """«Pipeline vs bounded loop» table for the N series (P5 inclusion decision)."""
    pipe_rows = _arm_rows(pipeline)
    bounded_rows = _arm_rows(bounded)
    pipe_green = sum(1 for result in pipeline if result.metrics.success)
    bounded_green = sum(1 for result in bounded if result.metrics.success)

    lines = [
        "# Agent N — pipeline vs bounded tool loop",
        "",
        f"- pipeline arm: {len(pipeline)} runs, GREEN {pipe_green} "
        f"({_pct(pipe_green, len(pipeline))}), model `{pipeline_meta.model_label}`",
        f"- bounded arm: {len(bounded)} runs, GREEN {bounded_green} "
        f"({_pct(bounded_green, len(bounded))}), flag `{bounded_meta.bounded_flag}`",
        f"- invented document ids: pipeline {sum(c.invented for c in pipe_rows)}, "
        f"bounded {sum(c.invented for c in bounded_rows)}",
        f"- tokens/run: pipeline {_arm_avg(pipeline, 'token_total'):.0f}, bounded {_arm_avg(bounded, 'token_total'):.0f}; "
        f"LLM calls/run: pipeline {_arm_avg(pipeline, 'llm_calls'):.1f}, bounded {_arm_avg(bounded, 'llm_calls'):.1f}",
        "",
        "| case | pipeline GREEN/runs | bounded GREEN/runs | pipeline tools | bounded tools | "
        "pipeline tok | bounded tok | pipeline refusal/drift | bounded refusal/drift | delta GREEN |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for pipe in pipe_rows:
        bnd = next((row for row in bounded_rows if row.case_id == pipe.case_id), None)
        if bnd is None:
            continue
        lines.append(
            f"| {pipe.case_id} | {pipe.green}/{pipe.runs} | {bnd.green}/{bnd.runs} | "
            f"{pipe.avg_tools:.1f} | {bnd.avg_tools:.1f} | {pipe.avg_tokens:.0f} | "
            f"{bnd.avg_tokens:.0f} | {pipe.refusals}/{pipe.drifts} | {bnd.refusals}/{bnd.drifts} | "
            f"{bnd.green - pipe.green:+d} |"
        )
    lines += [
        "",
        "> Inclusion rule (ADR 0033): bounded must not be worse on any series, must add no "
        "invented values and must stay within the configured hop/token ceilings; otherwise the "
        "flag stays off.",
        "",
    ]
    return "\n".join(lines) + "\n"


def _arm_rows(results: Sequence[LiveCaseResult]) -> list[_ArmRow]:
    grouped: dict[str, list[LiveCaseResult]] = {}
    for result in results:
        grouped.setdefault(result.case_id, []).append(result)
    rows = []
    for case_id in sorted(grouped, key=_case_sort_key):
        case_results = grouped[case_id]
        rows.append(
            _ArmRow(
                case_id=case_id,
                runs=len(case_results),
                green=sum(1 for result in case_results if result.metrics.success),
                avg_tools=sum(result.metrics.tool_calls for result in case_results) / len(case_results),
                refusals=sum(1 for result in case_results if result.metrics.template_refusal),
                drifts=sum(1 for result in case_results if result.metrics.topic_drift),
                invented=sum(len(result.trajectory.invented_document_ids) for result in case_results),
                avg_tokens=sum(result.token_total for result in case_results) / len(case_results),
            )
        )
    return rows


def _arm_avg(results: Sequence[LiveCaseResult], field: str) -> float:
    if not results:
        return 0.0
    return float(sum(getattr(result, field) for result in results)) / len(results)


def _case_sort_key(case_id: str) -> tuple[int, str]:
    digits = "".join(char for char in case_id if char.isdigit())
    return (int(digits or 0), case_id)


def _pct(part: int, total: int) -> str:
    if total <= 0:
        return "n/a"
    return f"{part * 100 / total:.0f}%"
