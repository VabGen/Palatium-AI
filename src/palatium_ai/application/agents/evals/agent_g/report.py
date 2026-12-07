# src/palatium_ai/application/agents/evals/agent_g/report.py

"""Render the Agent G baseline report (``docs/AGENT_G_BASELINE.md``).

The report answers one question per row — *did the general task get done, and did the
contract stay out of it* — and keeps the numbers comparable across steps: the grader hash
and the model label are stamped in the header, so a table produced by another grader or
another model cannot be read as a regression.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from palatium_ai.application.agents.evals.agent_g.stamp import recorded_sha256, stamp_line
from palatium_ai.application.agents.evals.agent_g.suite import G_SUITE_DEV, GSuite

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .live_runner import GLiveCaseResult, GLiveRunMeta


@dataclass(frozen=True, slots=True)
class GCaseRollup:
    case_id: str
    kind: str
    state: str
    green: int
    runs: int
    source_requests: int
    leaks: int
    reviews: int
    dominant_reason: str


def _reason_key(reason: str) -> str:
    return reason.split(":", 1)[0].strip() or reason.strip()


def rollup_cases(results: Sequence[GLiveCaseResult], *, suite: GSuite = G_SUITE_DEV) -> list[GCaseRollup]:
    by_case: dict[str, list[GLiveCaseResult]] = defaultdict(list)
    for result in results:
        by_case[result.case_id].append(result)
    rows: list[GCaseRollup] = []
    for case in suite.cases:
        runs = by_case.get(case.case_id)
        if not runs:
            continue
        reasons = Counter(_reason_key(reason) for run in runs if not run.metrics.success for reason in run.metrics.reasons)
        rows.append(
            GCaseRollup(
                case_id=case.case_id,
                kind=case.task_kind,
                state=case.state,
                green=sum(1 for run in runs if run.metrics.success),
                runs=len(runs),
                source_requests=sum(1 for run in runs if run.metrics.source_requested),
                leaks=sum(1 for run in runs if any(r.startswith("contract_leaked") for r in run.metrics.reasons)),
                reviews=sum(1 for run in runs if run.metrics.requires_review),
                dominant_reason=reasons.most_common(1)[0][0] if reasons else "",
            )
        )
    return rows


def _pct(part: int, total: int) -> str:
    return f"{part}/{total} ({100 * part / total:.0f}%)" if total else "0/0"


def render_g_baseline_markdown(
    results: Sequence[GLiveCaseResult],
    *,
    meta: GLiveRunMeta | None = None,
    suite: GSuite = G_SUITE_DEV,
) -> str:
    rows = rollup_cases(results, suite=suite)
    cases = {case.case_id: case for case in suite.cases}
    total_runs = len(results)
    green = sum(1 for result in results if result.metrics.success)
    source_requests = sum(1 for result in results if result.metrics.source_requested)
    leaks = sum(1 for result in results if any(r.startswith("contract_leaked") for r in result.metrics.reasons))
    reviews = sum(1 for result in results if result.metrics.requires_review)
    harness = sum(1 for result in results if result.metrics.red_class == "harness")

    lines: list[str] = []
    lines.append(f"# Agent G baseline — {suite.label}")
    lines.append("")
    lines.append(stamp_line())
    lines.append("")
    if meta is not None:
        lines.append(
            f"> Model: `{meta.model_label}` (provider `{meta.default_provider}`, gateway `{meta.gateway_base}`); "
            f"runs per case: {meta.runs}; cases: {len(meta.cases)}."
        )
        lines.append("")
    recorded = recorded_sha256() or "not recorded"
    lines.append(f"> Recorded grader hash: `{recorded}`.")
    lines.append("")
    lines.append("## Aggregate")
    lines.append("")
    lines.append("| metric | value |")
    lines.append("| --- | --- |")
    lines.append(f"| runs graded | {total_runs} |")
    lines.append(f"| green | {_pct(green, total_runs)} |")
    lines.append(f"| source request on a general task (primary) | {_pct(source_requests, total_runs)} |")
    lines.append(f"| contract value leaked into an unrelated answer | {_pct(leaks, total_runs)} |")
    lines.append(f"| review card raised | {_pct(reviews, total_runs)} |")
    lines.append(f"| harness errors | {_pct(harness, total_runs)} |")
    lines.append("")

    # task_kind × state matrix
    axes: dict[tuple[str, str], list[GLiveCaseResult]] = defaultdict(list)
    for result in results:
        case = cases.get(result.case_id)
        if case is None:
            continue
        axes[(case.task_kind, case.state)].append(result)
    lines.append("## By axis (task kind × source state)")
    lines.append("")
    lines.append("| kind | state | runs | green | source request | leak | review |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for (kind, state), group in sorted(axes.items()):
        lines.append(
            f"| {kind} | {state} | {len(group)} | {_pct(sum(1 for r in group if r.metrics.success), len(group))} | "
            f"{_pct(sum(1 for r in group if r.metrics.source_requested), len(group))} | "
            f"{_pct(sum(1 for r in group if any(x.startswith('contract_leaked') for x in r.metrics.reasons)), len(group))} | "
            f"{_pct(sum(1 for r in group if r.metrics.requires_review), len(group))} |"
        )
    lines.append("")

    lines.append("## By case")
    lines.append("")
    lines.append("| case | kind | state | green | source request | leak | review | dominant RED reason |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    lines.extend(
        f"| {row.case_id} | {row.kind} | {row.state} | {row.green}/{row.runs} | {row.source_requests} | "
        f"{row.leaks} | {row.reviews} | {row.dominant_reason or '—'} |"
        for row in rows
    )
    lines.append("")

    reasons = Counter(
        _reason_key(reason) for result in results if not result.metrics.success for reason in result.metrics.reasons
    )
    lines.append("## RED reason distribution")
    lines.append("")
    lines.append("| reason | count |")
    lines.append("| --- | --- |")
    for reason, count in reasons.most_common():
        lines.append(f"| {reason} | {count} |")
    if not reasons:
        lines.append("| — | 0 |")
    lines.append("")
    return "\n".join(lines)


__all__ = ["GCaseRollup", "render_g_baseline_markdown", "rollup_cases"]
