# src/palatium_ai/application/agents/evals/hardening/compare.py

"""Side-by-side table for two live artifacts (fixed ref vs working tree).

The comparison refuses to hide a thin measurement: a metric that only exists in a subset
of trials shows the ``n`` it actually has, and a suite whose artifact is partial is marked
``*`` in the table. "Mean over one trial" is printed as such instead of looking like a
mean over three.
"""

from __future__ import annotations

import math

from dataclasses import dataclass
from statistics import fmean, pstdev
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


@dataclass(frozen=True, slots=True)
class MetricRow:
    """One comparable metric: a suite rollup or a single case's pass rate."""

    suite_id: str
    metric: str
    baseline_mean: float
    baseline_std: float
    working_mean: float
    working_std: float
    delta: float
    baseline_n: int
    working_n: int
    partial: bool
    kind: str = "case"


def _rate(values: Sequence[bool]) -> tuple[float, float]:
    numeric = [1.0 if value else 0.0 for value in values]
    if not numeric:
        return 0.0, 0.0
    return fmean(numeric), pstdev(numeric) if len(numeric) > 1 else 0.0


def compare_reports(
    baseline: Mapping[str, Any],
    working: Mapping[str, Any],
) -> tuple[MetricRow, ...]:
    """Union of suites/metrics in both artifacts, with the measurement size made explicit."""
    baseline_suites = {str(suite.get("suite_id")): suite for suite in baseline.get("suites", ())}
    working_suites = {str(suite.get("suite_id")): suite for suite in working.get("suites", ())}
    rows: list[MetricRow] = []
    for suite_id in [*baseline_suites, *(name for name in working_suites if name not in baseline_suites)]:
        base_suite = baseline_suites.get(suite_id)
        work_suite = working_suites.get(suite_id)
        base_trials = [trial for trial in (base_suite or {}).get("trials", ()) if trial.get("measured")]
        work_trials = [trial for trial in (work_suite or {}).get("trials", ()) if trial.get("measured")]
        base_rates = [float(trial.get("pass_rate", 0.0)) for trial in base_trials]
        work_rates = [float(trial.get("pass_rate", 0.0)) for trial in work_trials]
        rows.append(
            MetricRow(
                suite_id=suite_id,
                metric="pass_rate",
                baseline_mean=fmean(base_rates) if base_rates else 0.0,
                baseline_std=pstdev(base_rates) if len(base_rates) > 1 else 0.0,
                working_mean=fmean(work_rates) if work_rates else 0.0,
                working_std=pstdev(work_rates) if len(work_rates) > 1 else 0.0,
                delta=(fmean(work_rates) - fmean(base_rates)) if base_rates and work_rates else float("nan"),
                baseline_n=len(base_rates),
                working_n=len(work_rates),
                partial=bool((base_suite or {}).get("partial")) or bool((work_suite or {}).get("partial")),
                kind="suite",
            ),
        )
        case_names: list[str] = []
        for suite in (base_suite or {}).get("trials", ()):
            for name in suite.get("case_outcomes", {}):
                if name not in case_names:
                    case_names.append(str(name))
        for suite in (work_suite or {}).get("trials", ()):
            for name in suite.get("case_outcomes", {}):
                if name not in case_names:
                    case_names.append(str(name))
        for case_name in sorted(case_names):
            base_values = [
                bool(trial["case_outcomes"][case_name]) for trial in base_trials if case_name in trial.get("case_outcomes", {})
            ]
            work_values = [
                bool(trial["case_outcomes"][case_name]) for trial in work_trials if case_name in trial.get("case_outcomes", {})
            ]
            base_case_mean, base_case_std = _rate(base_values)
            work_case_mean, work_case_std = _rate(work_values)
            rows.append(
                MetricRow(
                    suite_id=suite_id,
                    metric=case_name,
                    baseline_mean=base_case_mean,
                    baseline_std=base_case_std,
                    working_mean=work_case_mean,
                    working_std=work_case_std,
                    delta=(work_case_mean - base_case_mean if base_values and work_values else float("nan")),
                    baseline_n=len(base_values),
                    working_n=len(work_values),
                    partial=bool((base_suite or {}).get("partial")) or bool((work_suite or {}).get("partial")),
                ),
            )
    return tuple(rows)


def _cells(row: MetricRow) -> tuple[str, str, str, str]:
    base = f"{row.baseline_mean:.2f} ± {row.baseline_std:.2f} (n={row.baseline_n})"
    work = f"{row.working_mean:.2f} ± {row.working_std:.2f} (n={row.working_n})"
    delta = "n/a" if math.isnan(row.delta) else f"{row.delta:+.2f}"
    count = f"{max(row.baseline_n, row.working_n)}"
    if row.partial:
        count += "*"
    return base, work, delta, count


def render_comparison(
    rows: Sequence[MetricRow],
    *,
    baseline_label: str,
    working_label: str,
) -> str:
    """Markdown table: metric | baseline mean/std | working mean/std | Δ | cases."""
    lines = [
        f"| metric | {baseline_label} mean ± std | {working_label} mean ± std | Δ | n |",
        "| --- | --- | --- | --- | --- |",
    ]
    lines.extend(
        f"| {row.suite_id}::{row.metric} | {base} | {work} | {delta} | {count} |"
        for row in rows
        for base, work, delta, count in (_cells(row),)
    )
    partial = [f"{row.suite_id}: partial artifact — mean covers measured trials only" for row in rows if row.partial]
    if partial:
        lines.append("")
        lines.extend(f"- {line}" for line in dict.fromkeys(partial))
    return "\n".join(lines)


__all__ = ["MetricRow", "compare_reports", "render_comparison"]
