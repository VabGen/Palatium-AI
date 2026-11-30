# scripts/scenario_report.py

"""Rendering for the scenario runner: console dialogue, ``dialogue.md``, whitelisted JSONL.

Two audiences, two shapes:

* the console/``dialogue.md`` is for a human reading the conversation — it carries the
  actual utterances, which is why it is written under ``artifacts/`` (gitignored);
* ``turns.jsonl``/``metrics.json`` are telemetry — ids and counts only. No user text, no
  answer text, no attachment content. The whitelist lives in
  :meth:`scenario_observe.TurnObservation.whitelisted`, and this module never adds a key
  of its own to that row.
"""

from __future__ import annotations

import json

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from scenario_checks import LivenessSummary, TurnVerdict
    from scenario_observe import FixtureBaseline, TurnObservation
    from scenario_schema import Scenario

__all__ = [
    "ScenarioRun",
    "render_baseline_table",
    "render_console",
    "render_dialogue",
    "shipped_copy_counts",
    "write_jsonl",
    "write_run_artifacts",
]

#: Console footnote for the money column. The runner registers tier prices from the local
#: stub card (``register_tier_costs``), so the number is an estimate for comparison only —
#: the gateway never bills a synthetic turn.
COST_SOURCE = "local_card"

#: Console width for the answer preview (the full text goes to ``dialogue.md``).
_PREVIEW_CHARS = 400


@dataclass(frozen=True, slots=True)
class ScenarioRun:
    """One scenario's executed turns and their verdicts (indices line up)."""

    scenario: Scenario
    observations: tuple[TurnObservation, ...]
    verdicts: tuple[TurnVerdict, ...]
    wall_ms: int

    @property
    def failed_turns(self) -> tuple[int, ...]:
        return tuple(index + 1 for index, verdict in enumerate(self.verdicts) if not verdict.passed)

    @property
    def warned_turns(self) -> tuple[int, ...]:
        return tuple(index + 1 for index, verdict in enumerate(self.verdicts) if verdict.warned)

    @property
    def passed(self) -> bool:
        return not self.failed_turns


def _ms(value: int | None) -> str:
    return "—" if value is None else f"{value}ms"


def _usd(value: float | None) -> str:
    return "—" if value is None else f"${value:.6f}"


def _turn_header(observation: TurnObservation) -> str:
    hops = observation.hops
    parts = [
        f"kind={observation.state.kind or 'unknown'}",
        f"status={observation.status}",
        f"locale={observation.locale or '—'}",
        f"ttft={_ms(observation.ttft_answer_ms)}",
        f"hop={_ms(hops.total_ms if hops else None)}",
        f"calls={hops.llm_calls if hops else '—'}",
        f"cost={_usd(hops.cost_usd_total if hops else None)}",
    ]
    if observation.state.budget_exhausted:
        parts.append(f"budget={observation.state.budget_exhausted}")
    return " ".join(parts)


def render_console(run: ScenarioRun) -> str:
    """Human-readable conversation + metrics for the terminal."""
    scenario = run.scenario
    lines = [f"▶ {scenario.id}  «{scenario.title}»  [{scenario.category}]"]
    for index, observation in enumerate(run.observations, start=1):
        verdict = run.verdicts[index - 1]
        lines.append(f"  turn {index}  user > {observation.user_text}")
        answer = observation.answer_text.strip() or "(пустой ответ)"
        preview = answer if len(answer) <= _PREVIEW_CHARS else answer[:_PREVIEW_CHARS] + "…"
        lines.extend(f"          ai   > {answer_line}" for answer_line in (preview.splitlines() or [""]))
        lines.append(f"          {_turn_header(observation)}")
        status = "✓" if verdict.passed else "✗"
        lines.append(
            f"          {status} checks {len(verdict.checks)} (failed {len(verdict.failed)}, warned {len(verdict.warned)})"
        )
        rendered = _render_verdict_lines(verdict)
        if rendered:
            lines.extend(rendered)
    lines.append("")
    return "\n".join(lines)


def _render_verdict_lines(verdict: TurnVerdict) -> list[str]:
    from scenario_checks import render_verdict

    rendered = render_verdict(verdict)
    return rendered.splitlines() if rendered else []


def render_dialogue(runs: Sequence[ScenarioRun]) -> str:
    """``dialogue.md``: the transcript a human reads to judge "живой" or not."""
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%SZ")
    lines = [
        "# Scenario dialogue",
        "",
        f"Generated: {stamp}",
        "",
        "> Local artefact (gitignored). Synthetic utterances only — no customer document.",
        "",
    ]
    for run in runs:
        scenario = run.scenario
        lines.append(f"## {scenario.id} — {scenario.title}")
        lines.append("")
        if scenario.description:
            lines.append(scenario.description.strip())
            lines.append("")
        lines.append(f"- category: `{scenario.category}`")
        lines.append(f"- locale: `{scenario.locale}`")
        lines.append(f"- verdict: {'PASS' if run.passed else 'FAIL'}")
        if scenario.profile:
            seeded = ", ".join(f"{slot}={value}" for slot, value in scenario.profile.items())
            lines.append(f"- seeded profile: {seeded}")
        lines.append("")
        for index, observation in enumerate(run.observations, start=1):
            verdict = run.verdicts[index - 1]
            lines.append(f"### turn {index}")
            lines.append("")
            lines.append(f"**user:** {observation.user_text}")
            lines.append("")
            lines.append(f"**assistant:** {observation.answer_text.strip() or '(пустой ответ)'}")
            lines.append("")
            lines.append(f"`{_turn_header(observation)}`")
            lines.append("")
            failed = [check for check in verdict.checks if check.failed]
            warned = [check for check in verdict.checks if check.outcome == "warn"]
            lines.extend(f"- ❌ `{check.name}`: {check.detail}" for check in failed)
            lines.extend(f"- ⚠️ `{check.name}`: {check.detail}" for check in warned)
            if not failed and not warned:
                lines.append(f"- ✅ all {len(verdict.checks)} checks passed")
            lines.append("")
    return "\n".join(lines)


def render_baseline_table(
    runs: Sequence[ScenarioRun],
    baseline: FixtureBaseline,
) -> str:
    """Observed vs the 2026-11-18 ceiling, per turn (the compare the owner asked for)."""
    header = f"{'scenario/turn':<34} {'kind':<21} {'calls':>9} {'hop_ms':>13} {'baseline_ms':>12} {'cost_usd':>11}"
    lines = [header, "-" * len(header)]
    for run in runs:
        for index, observation in enumerate(run.observations, start=1):
            hops = observation.hops
            ceiling = baseline.ceiling_for(observation.state.kind)
            calls = hops.llm_calls if hops else None
            hop_ms = hops.total_ms if hops else None
            calls_cell = "—" if calls is None else f"{calls}/{ceiling.max_llm_calls if ceiling else '?'}"
            ms_cell = "—" if hop_ms is None else f"{hop_ms}/{ceiling.latency_budget_ms if ceiling else '?'}"
            base_ms = baseline.baseline_ms(observation.state.kind)
            cost = hops.cost_usd_total if hops else None
            label = f"{run.scenario.id[:22]}/t{index}"
            lines.append(
                f"{label:<34} {observation.state.kind or 'unknown':<21} {calls_cell:>9} {ms_cell:>13} "
                f"{(str(base_ms) if base_ms is not None else '—'):>12} {_usd(cost):>11}"
            )
    lines.append("")
    lines.append(
        f"Baseline: {baseline.source} ({baseline.date}); cells are observed/ceiling. "
        "calls and cost are compared, latency is reported (gate not enabled yet). "
        f"Cost is an estimate against the local stub card (cost_source={COST_SOURCE}), not a bill."
    )
    return "\n".join(lines)


def shipped_copy_counts(runs: Sequence[ScenarioRun]) -> dict[str, int]:
    """How often an answer was shipped copy instead of the writer's own text.

    Live turns are composed by the model; shipped copy answers only a terminal turn
    (``budget_exhausted``) or a meta-answer tripped by the I20 gate. Both renderers stamp
    the document with ``TEMPLATE_CONFIDENCE`` (1.0), so one number measures both paths
    without reading answer text — the metric the greeting templates are judged by.
    """
    total = 0
    exhausted = 0
    templated = 0
    for run in runs:
        for observation in run.observations:
            total += 1
            if observation.state.budget_exhausted:
                exhausted += 1
            if observation.confidence >= 1.0:
                templated += 1
    return {"turns": total, "budget_exhausted": exhausted, "template_confidence": templated}


def render_summary(runs: Sequence[ScenarioRun]) -> str:
    """One row per scenario: the line a CI job would read."""
    header = f"{'scenario':<38} {'turns':>5} {'pass':>5} {'fail':>5} {'warn':>5} {'wall_ms':>8}"
    lines = [header, "-" * len(header)]
    for run in runs:
        passed = sum(1 for verdict in run.verdicts if verdict.passed)
        failed = len(run.failed_turns)
        warned = sum(len(verdict.warned) for verdict in run.verdicts)
        lines.append(f"{run.scenario.id:<38} {len(run.observations):>5} {passed:>5} {failed:>5} {warned:>5} {run.wall_ms:>8}")
    total_failed = sum(len(run.failed_turns) for run in runs)
    counts = shipped_copy_counts(runs)
    lines.append("")
    lines.append(
        f"shipped copy: {counts['template_confidence']}/{counts['turns']} answer(s) "
        f"(budget_exhausted={counts['budget_exhausted']}) — the rest are composed by the writer"
    )
    lines.append("PASS" if total_failed == 0 else f"FAIL ({total_failed} turn(s))")
    return "\n".join(lines)


def write_jsonl(path: Path, rows: Iterable[dict[str, object]]) -> int:
    """Append whitelisted rows; returns the number written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            count += 1
    return count


def write_run_artifacts(
    out_dir: Path,
    runs: Sequence[ScenarioRun],
    baseline: FixtureBaseline | None,
    *,
    liveness: LivenessSummary | None = None,
) -> dict[str, Path]:
    """Write ``dialogue.md``, ``turns.jsonl`` and ``metrics.json`` under ``out_dir``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    dialogue_path = out_dir / "dialogue.md"
    dialogue_path.write_text(render_dialogue(runs), encoding="utf-8")

    turns_path = out_dir / "turns.jsonl"
    write_jsonl(turns_path, (obs.whitelisted() for run in runs for obs in run.observations))

    metrics_path = out_dir / "metrics.json"
    metrics_path.write_text(
        json.dumps(_metrics_document(runs, baseline, liveness), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {"dialogue": dialogue_path, "turns": turns_path, "metrics": metrics_path}


def _scenario_metrics(run: ScenarioRun) -> dict[str, object]:
    """One scenario's whitelisted metrics row (no utterance text, no check details)."""
    return {
        "scenario_id": run.scenario.id,
        "category": run.scenario.category,
        "turns": len(run.observations),
        "failed_turns": list(run.failed_turns),
        "wall_ms": run.wall_ms,
        "turn_rows": [observation.whitelisted() for observation in run.observations],
        "failed_checks": [
            {"turn": index + 1, "check": check.name, "detail": check.detail}
            for index, verdict in enumerate(run.verdicts)
            for check in verdict.failed
        ],
    }


def _metrics_document(
    runs: Sequence[ScenarioRun],
    baseline: FixtureBaseline | None,
    liveness: LivenessSummary | None = None,
) -> dict[str, object]:
    scenarios = [_scenario_metrics(run) for run in runs]
    document: dict[str, object] = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        # Money is computed locally from the stub tier card; never treat it as an invoice.
        "cost_source": COST_SOURCE,
        "baseline": (
            None if baseline is None else {"source": baseline.source, "date": baseline.date, "ceilings": len(baseline.ceilings)}
        ),
        "scenarios": scenarios,
    }
    if liveness is not None:
        # Counts and one closed outcome — no answer text (I4 / whitelist).
        document["liveness"] = {
            "spoken_answers": liveness.spoken_answers,
            "distinct_closings": liveness.distinct_closings,
            "outcome": liveness.outcome,
        }
    # Shipped copy vs the writer's own text: the metric a greeting template is judged by.
    document["shipped_copy"] = shipped_copy_counts(runs)
    return document
