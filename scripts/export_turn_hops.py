#!/usr/bin/env python
"""Export a scrubbed ``agent.turn.hops`` snapshot for the SPEC-004 §8 baseline.

Why this exists
---------------
The §8 table («18 реальных ходов «было → стало»») stayed open for two waves because the
numbers could only be produced by reading a log, and a hand-copied table is not evidence:
nobody can re-derive it, and a typo looks exactly like a measurement. This script is the
reproducible half — measurements come from the log, labels come from an explicit decision
file, and the verdict comes from the shipped policy table (the same evaluator the golden
gate uses).

Two sources, never mixed
------------------------
``--input`` (JSONL)
    Structlog JSON lines. ``agent.turn.hops`` events are used; the event carries
    ``hop_total_ms``, ``llm_calls`` and ``cost_usd_total`` but **no task kind** — verified
    in ``_emit_hop_observability``, which logs hop timings and token totals only.
``--labels`` (JSON)
    ``{"baseline": "pre-fix", "cases": [{"task_id": …, "case_id": …,
    "observed_kind": …, "target_intent": …}]}``. ``observed_kind`` is the classifier's fact,
    ``target_intent`` the owner's routing decision (§10 п.4). The script never infers one
    from the other and never reads the message text.

Scrubbing
---------
The artefact keeps a whitelist: ``case_id``, the two labels and three measurements. Thread,
task and trace identifiers stay in the log; ``case_id`` is the only name that survives.

Usage
-----
    uv run python scripts/export_turn_hops.py --input hops.jsonl --labels labels.json
        --unit successful_calls --out tests/golden/fixtures/turn_hops_2026-11-18.json
        --date 2026-11-18
    uv run python scripts/export_turn_hops.py --input hops.jsonl --labels labels.json
        --unit all_llm_calls --out /tmp/preview.json --dry-run

``--unit`` is required: the pre-fix meter counted **successful** calls, the current one
counts **every request** (SPEC-004 §10 п.4), and the two columns are not comparable in a
"before → after" table. The script resolves the field by the flag — ``llm_calls`` for
attempts, ``llm_calls_successful`` for successes — and, on a legacy event that has no
split field, records the ``unit_note`` saying so instead of reinterpreting silently.

``--dry-run`` prints the per-case verdicts and writes nothing. An existing ``--out`` is
never overwritten: the pre-fix baseline is evidence, and a fixed system gets a *new* file.
"""

from __future__ import annotations

import argparse
import json
import sys

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from palatium_ai.application.orchestration.turn_budget import (
    ReportTarget,
    TurnHopCase,
    TurnHopFixture,
    TurnHopMeta,
    evaluate_fixture,
    judge_case,
    report_lines,
    summarize,
)
from palatium_ai.domain.policies.turn_budget import BUDGET_AXES
from palatium_ai.domain.policies.types import TaskKind

#: The only event key this script reads; everything else in the line is ignored.
_HOPS_EVENT: Final[str] = "agent.turn.hops"

#: Measurement fields lifted from the event. A whitelist, not "whatever the log had":
#: 040 forbids carrying unlisted fields into an artefact. ``calls`` is resolved by
#: ``--unit``: the pre-fix meter logged successes under ``llm_calls``, the current one
#: logs attempts there and keeps successes in ``llm_calls_successful`` (SPEC-004 §10 п.4).
_BASE_MEASUREMENT_KEYS: Final[tuple[str, ...]] = ("hop_total_ms", "cost_usd_total")

_HopsUnit = Literal["successful_calls", "all_llm_calls"]

_UNIT_NOTES: Final[dict[_HopsUnit, str]] = {
    "all_llm_calls": "attempts: every chat request of the turn, retries included",
    "successful_calls": "completions with a usage sample; the pre-fix meter counted these only",
}

#: Legacy events (pre-fix logs) have no split field: their ``llm_calls`` *was* successes.
_LEGACY_SUCCESS_NOTE: Final[str] = "legacy event: the pre-fix meter counted successful calls only"


class ExportError(RuntimeError):
    """The snapshot cannot be produced, and the reason is named."""


class LabelCase(BaseModel):
    """One label decision: which log turn, and what it should have been."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    task_id: str = Field(min_length=1)
    case_id: str = Field(min_length=1)
    #: The log's fact — a classifier output, so a ``TaskKind`` (not a report label).
    observed_kind: TaskKind
    #: The owner's decision «после» (§10 п.4).
    target_intent: ReportTarget


class LabelFile(BaseModel):
    """The decision file: baseline name + one label per case."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    baseline: str = Field(min_length=1)
    cases: tuple[LabelCase, ...] = Field(min_length=1)


@dataclass(frozen=True, slots=True)
class HopMeasurement:
    """The three numbers one ``agent.turn.hops`` event contributes."""

    total_ms: int
    calls: int
    usd: float
    #: Which axis ``calls`` came from in this event, so a mixed log is caught, not averaged.
    unit_note: str


def _require_mapping(value: object, *, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        msg = f"{what} must be a JSON object, got {type(value).__name__}"
        raise ExportError(msg)
    return value


def _resolve_calls(event: dict[str, Any], *, unit: _HopsUnit) -> tuple[int, str]:
    """Pick the count column named by ``--unit``; never guess between two axes."""
    if unit == "all_llm_calls":
        field = "llm_calls"
        note = _UNIT_NOTES[unit]
    elif "llm_calls_successful" in event:
        field = "llm_calls_successful"
        note = _UNIT_NOTES[unit]
    else:
        # A pre-fix log has one column and it counts successes — that is a fact about the
        # log, stated in the note, not a silent reinterpretation of ``llm_calls``.
        field = "llm_calls"
        note = _LEGACY_SUCCESS_NOTE
    value = event.get(field)
    if not isinstance(value, int):
        msg = f"event is missing integer {field} for unit {unit}"
        raise ExportError(msg)
    return value, note


def _measurement_from(event: dict[str, Any], *, case_id: str, unit: _HopsUnit) -> HopMeasurement:
    """Read the three numbers, refusing a partial event instead of emitting a zero."""
    missing = [key for key in _BASE_MEASUREMENT_KEYS if key not in event]
    if missing:
        msg = f"{case_id}: hops event is missing {missing}; a partial turn is not a measurement"
        raise ExportError(msg)
    total_ms = event["hop_total_ms"]
    usd = event["cost_usd_total"]
    try:
        calls, unit_note = _resolve_calls(event, unit=unit)
    except ExportError as exc:
        msg = f"{case_id}: {exc}"
        raise ExportError(msg) from exc
    if not isinstance(total_ms, int):
        msg = f"{case_id}: hop_total_ms must be an integer"
        raise ExportError(msg)
    if not isinstance(usd, (int, float)):
        msg = f"{case_id}: cost_usd_total must be a number"
        raise ExportError(msg)
    return HopMeasurement(total_ms=total_ms, calls=calls, usd=round(float(usd), 6), unit_note=unit_note)


def read_hops_events(path: Path) -> dict[str, dict[str, Any]]:
    """Index ``agent.turn.hops`` events by ``task_id``; a non-JSON line is an error."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        msg = f"log {path} is unreadable: {exc}"
        raise ExportError(msg) from exc

    events: dict[str, dict[str, Any]] = {}
    for lineno, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw: object = json.loads(line)
        except json.JSONDecodeError as exc:
            msg = f"{path}:{lineno} is not JSON: {exc}"
            raise ExportError(msg) from exc
        event = _require_mapping(raw, what=f"{path}:{lineno}")
        if event.get("event") != _HOPS_EVENT:
            continue
        task_id = event.get("task_id")
        if not isinstance(task_id, str) or not task_id.strip():
            msg = f"{path}:{lineno} is a hops event without task_id"
            raise ExportError(msg)
        if task_id in events:
            msg = f"{path}:{lineno} repeats task_id {task_id!r}; one turn, one event"
            raise ExportError(msg)
        events[task_id] = event
    if not events:
        msg = f"{path} contains no {_HOPS_EVENT} events"
        raise ExportError(msg)
    return events


def load_labels(path: Path) -> LabelFile:
    """Parse the decision file; a bad label is a named error, not a silent default."""
    try:
        raw: object = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        msg = f"labels {path} are unreadable: {exc}"
        raise ExportError(msg) from exc
    except json.JSONDecodeError as exc:
        msg = f"labels {path} are not JSON: {exc}"
        raise ExportError(msg) from exc
    try:
        payload = LabelFile.model_validate(raw)
    except ValidationError as exc:
        msg = f"labels {path} are invalid: {exc}"
        raise ExportError(msg) from exc
    case_ids = [item.case_id for item in payload.cases]
    if len(set(case_ids)) != len(case_ids):
        msg = f"labels {path} repeat a case_id: {case_ids}"
        raise ExportError(msg)
    return payload


def build_cases(
    events: dict[str, dict[str, Any]],
    labels: LabelFile,
    *,
    unit: _HopsUnit,
) -> tuple[TurnHopCase, ...]:
    """Join measurements to labels; the verdict is computed, never copied."""
    cases: list[TurnHopCase] = []
    for label in labels.cases:
        event = events.get(label.task_id)
        if event is None:
            msg = f"{label.case_id}: task_id {label.task_id!r} has no hops event in the log"
            raise ExportError(msg)
        measurement = _measurement_from(event, case_id=label.case_id, unit=unit)
        probe = TurnHopCase(
            case_id=label.case_id,
            observed_kind=label.observed_kind,
            target_intent=label.target_intent,
            ms=measurement.total_ms,
            calls=measurement.calls,
            usd=measurement.usd,
        )
        cases.append(probe.model_copy(update={"fail": judge_case(probe).failed}))
    return tuple(cases)


def _single_unit_note(events: dict[str, dict[str, Any]], labels: LabelFile, *, unit: _HopsUnit) -> str:
    """The single measurement axis of a snapshot.

    A log mixing pre- and post-fix events is not a baseline, it is two baselines glued
    together — the numbers would mean different things in the same column.
    """
    notes = {_measurement_from(events[label.task_id], case_id=label.case_id, unit=unit).unit_note for label in labels.cases}
    if len(notes) > 1:
        msg = f"the log mixes measurement units {sorted(notes)}; split it before exporting a baseline"
        raise ExportError(msg)
    return notes.pop()


def build_fixture(
    *,
    baseline: str,
    date: str,
    unit: _HopsUnit,
    unit_note: str,
    cases: tuple[TurnHopCase, ...],
) -> TurnHopFixture:
    """The artefact as a typed value — the same model the gate loads."""
    return TurnHopFixture(
        meta=TurnHopMeta(
            source=_HOPS_EVENT,
            date=date,
            unit=unit,
            unit_note=unit_note,
            scrubbed=True,
            baseline=baseline,
        ),
        cases=cases,
    )


def fixture_payload(fixture: TurnHopFixture) -> dict[str, Any]:
    """Serialise with a fixed field order and the scrubbing whitelist as the schema."""
    return {
        "meta": {
            "source": fixture.meta.source,
            "date": fixture.meta.date,
            "unit": fixture.meta.unit,
            "unit_note": fixture.meta.unit_note,
            "scrubbed": True,
            "baseline": fixture.meta.baseline,
        },
        "cases": [
            {
                "case_id": case.case_id,
                "observed_kind": case.observed_kind,
                "target_intent": case.target_intent,
                "ms": case.ms,
                "calls": case.calls,
                "usd": case.usd,
                "fail": [axis for axis in BUDGET_AXES if axis in case.fail],
            }
            for case in fixture.cases
        ],
    }


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Export a scrubbed agent.turn.hops baseline.")
    parser.add_argument("--input", type=Path, required=True, help="JSONL log with agent.turn.hops events")
    parser.add_argument("--labels", type=Path, required=True, help="JSON decision file (baseline + cases)")
    parser.add_argument("--out", type=Path, required=True, help="fixture path; never overwritten")
    parser.add_argument("--date", required=True, help="snapshot date (YYYY-MM-DD)")
    parser.add_argument(
        "--unit",
        required=True,
        choices=("successful_calls", "all_llm_calls"),
        help="which axis the calls column measures (required: the two are not comparable)",
    )
    parser.add_argument("--dry-run", action="store_true", help="print the report, write nothing")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    unit: _HopsUnit = args.unit
    try:
        events = read_hops_events(args.input)
        labels = load_labels(args.labels)
        cases = build_cases(events, labels, unit=unit)
        unit_note = _single_unit_note(events, labels, unit=unit)
        fixture = build_fixture(baseline=labels.baseline, date=args.date, unit=unit, unit_note=unit_note, cases=cases)
        summary = summarize(evaluate_fixture(fixture))
    except ExportError as exc:
        print(f"export-turn-hops: {exc}", file=sys.stderr)
        return 1

    for line in report_lines(fixture):
        print(line)
    if summary.mismatched:
        # Freshly computed verdicts cannot disagree with themselves; this can only happen
        # if a label is edited after the fact, so it is a hard stop, not a warning.
        print(f"export-turn-hops: verdict mismatch in {list(summary.mismatched)}", file=sys.stderr)
        return 1

    if args.dry_run:
        print(f"export-turn-hops: dry-run, nothing written (would be {args.out})")
        return 0
    if args.out.exists():
        print(
            f"export-turn-hops: {args.out} exists — a baseline is evidence and is not rewritten; "
            "pick a new file name (the post-fix snapshot must be a new artefact)",
            file=sys.stderr,
        )
        return 1

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(fixture_payload(fixture), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"export-turn-hops: wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
