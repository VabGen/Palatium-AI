#!/usr/bin/env python3
# scripts/run_agent_n_baseline.py

"""Grade Agent-N RED baseline fixtures and optionally write docs/AGENT_BASELINE.md.

Offline by default (synthetic trajectories). Does not call LLMs unless --judge
and PALATIUM_EVAL_LIVE_JUDGE=1.
"""

from __future__ import annotations

import argparse
import sys

from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3, help="Runs per case (default 3)")
    parser.add_argument(
        "--write",
        type=Path,
        default=None,
        help="Write markdown report to this path (e.g. docs/AGENT_BASELINE.md)",
    )
    parser.add_argument(
        "--model",
        default="n/a (offline fixtures)",
        help="Model label recorded in the report",
    )
    parser.add_argument(
        "--judge",
        action="store_true",
        help="Reserved: live LLM judge (requires PALATIUM_EVAL_LIVE_JUDGE=1); no-op offline",
    )
    args = parser.parse_args(argv)

    from palatium_ai.application.agents.evals.agent_n.report import (
        grade_all_baseline_runs,
        render_baseline_markdown,
    )

    if args.judge:
        print(
            "LLM judge skipped offline; rubric at evals/agent_n/judge_rubric.md "
            "(set PALATIUM_EVAL_LIVE_JUDGE=1 for live).",
            file=sys.stderr,
        )

    rows = grade_all_baseline_runs(runs=args.runs)
    red = sum(1 for row in rows if not row.success)
    print(f"graded={len(rows)} red={red} green={len(rows) - red} runs_per_case={args.runs}")
    for row in rows:
        status = "PASS" if row.success else "RED"
        print(
            f"{row.case_id} r{row.run_index}: {status} "
            f"tools={row.tool_calls} stop={row.stop_reason} "
            f"refusal={row.template_refusal} clarify={row.unnecessary_clarify} "
            f"drift={row.topic_drift} :: {'; '.join(row.reasons)}"
        )

    report = render_baseline_markdown(rows, model=args.model, runs=args.runs)
    if args.write is not None:
        args.write.parent.mkdir(parents=True, exist_ok=True)
        args.write.write_text(report, encoding="utf-8")
        print(f"wrote {args.write}")
    return 0 if red == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
