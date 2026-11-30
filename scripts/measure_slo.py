#!/usr/bin/env python
"""SPEC-007 §5 — the shadow report: what ``enforce`` would have cut, on real traffic.

The rollout from ``shadow`` to ``enforce`` is a product decision, not a calendar event. The
input to that decision is this report: the log already carries both halves of the answer, and
nothing here has to guess.

Two event types, joined on ``task_id``
--------------------------------------
``turn.budget.would_exhaust``
    Emitted by ``pre_send_gate`` in ``shadow`` mode, at most once per axis per turn. It names
    the axis, the ceiling, the measured value at the stop, and the ``task_kind`` of the turn —
    the only place the log states an intent, because ``agent.turn.hops`` deliberately does not.
``agent.turn.hops``
    The turn's totals (``hop_total_ms``, ``llm_calls``, ``llm_calls_successful``,
    ``cost_usd_total``). It cannot say what would have been cut; it says what was spent.

What the report claims, and what it refuses to claim
----------------------------------------------------
For each intent row: how many turns ran, how many would have been stopped, on which axes, and
the spend that the stop would have removed (``llm_calls - actual`` / ``cost_usd_total -
spent_usd``). A turn that has a verdict but no hops event is *unfinished* — a crashed turn is
not a measurement, so it is counted in its own column instead of entering the savings as a
zero. A missing ``llm_calls_successful`` is reported, never substituted: the guard counts
attempts, and a pre-fix log counted successes only.

Usage
-----
    uv run python scripts/measure_slo.py --shadow-report --input hops.jsonl
    uv run python scripts/measure_slo.py --shadow-report --input hops.jsonl --json

Reads a log, writes a table; it never touches the database and never calls a model.
"""

from __future__ import annotations

import argparse
import json
import sys

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

from palatium_ai.domain.policies.turn_budget import BUDGET_AXES, BudgetAxis

_SHADOW_EVENT: Final[str] = "turn.budget.would_exhaust"
_HOPS_EVENT: Final[str] = "agent.turn.hops"
_UNKNOWN_INTENT: Final[str] = "(unbound)"


#: What the turn spent, as far as the log can say. ``None`` = the event did not have it.
@dataclass(frozen=True, slots=True)
class Spend:
    total_ms: int | None = None
    calls: int | None = None
    successes: int | None = None
    usd: float | None = None


@dataclass(frozen=True, slots=True)
class Verdict:
    """One stop the guard would have made: the axis, and the numbers it quoted."""

    axis: BudgetAxis
    limit: float
    actual: float


@dataclass(frozen=True, slots=True)
class ShadowTurn:
    """A turn with at least one shadow verdict, joined to what it actually spent."""

    task_id: str
    task_kind: str
    verdicts: tuple[Verdict, ...]
    spend: Spend


@dataclass(frozen=True, slots=True)
class IntentStats:
    """One intent: how the guard would have treated its turns."""

    task_kind: str
    turns: int
    cut: int
    axes: dict[str, int]
    saved_calls: int
    saved_usd: float
    unmeasured: int


@dataclass(frozen=True, slots=True)
class ShadowReport:
    turns: tuple[ShadowTurn, ...]
    unfinished: tuple[str, ...]
    duplicates: int
    hops_turns: int
    split_field_turns: int

    @property
    def cut(self) -> int:
        return len(self.turns)

    def by_intent(self) -> tuple[IntentStats, ...]:
        groups: defaultdict[str, list[ShadowTurn]] = defaultdict(list)
        for turn in self.turns:
            groups[turn.task_kind].append(turn)
        stats = [self._stats(kind, turns) for kind, turns in groups.items()]
        return tuple(sorted(stats, key=lambda row: (-row.cut, -row.turns, row.task_kind)))

    @staticmethod
    def _stats(task_kind: str, turns: list[ShadowTurn]) -> IntentStats:
        axes: defaultdict[str, int] = defaultdict(int)
        saved_calls = 0
        saved_usd = 0.0
        unmeasured = 0
        for turn in turns:
            flagged = {verdict.axis for verdict in turn.verdicts}
            for axis in flagged:
                axes[axis] += 1
            measured = turn.spend.calls is not None and turn.spend.usd is not None
            if not measured:
                unmeasured += 1
            call_stop = next((v for v in turn.verdicts if v.axis == "calls"), None)
            if call_stop is not None and turn.spend.calls is not None:
                saved_calls += max(0, turn.spend.calls - int(call_stop.actual))
            cost_stop = next((v for v in turn.verdicts if v.axis == "cost"), None)
            if cost_stop is not None and turn.spend.usd is not None:
                saved_usd += max(0.0, turn.spend.usd - cost_stop.actual)
        return IntentStats(
            task_kind=task_kind,
            turns=len(turns),
            cut=len(turns),
            axes={axis: axes.get(axis, 0) for axis in BUDGET_AXES},
            saved_calls=saved_calls,
            saved_usd=round(saved_usd, 6),
            unmeasured=unmeasured,
        )


class ReportError(RuntimeError):
    """The report cannot be produced, and the reason is named."""


def _require_mapping(value: object, *, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        msg = f"{what} must be a JSON object, got {type(value).__name__}"
        raise ReportError(msg)
    return value


def _number(event: dict[str, Any], key: str, *, where: str) -> float:
    value = event.get(key)
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        msg = f"{where}: {key} must be a number"
        raise ReportError(msg)
    return float(value)


def _optional_int(event: dict[str, Any], key: str, *, where: str) -> int | None:
    if key not in event:
        return None
    value = event[key]
    if not isinstance(value, int) or isinstance(value, bool):
        msg = f"{where}: {key} must be an integer"
        raise ReportError(msg)
    return value


def _optional_float(event: dict[str, Any], key: str, *, where: str) -> float | None:
    if key not in event:
        return None
    value = event[key]
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        msg = f"{where}: {key} must be a number"
        raise ReportError(msg)
    return float(value)


def _axis(event: dict[str, Any], *, where: str) -> BudgetAxis:
    value = event.get("axis")
    if value not in BUDGET_AXES:
        msg = f"{where}: axis must be one of {list(BUDGET_AXES)}, got {value!r}"
        raise ReportError(msg)
    return cast("BudgetAxis", value)  # membership in BUDGET_AXES is the check


def _spend_from(event: dict[str, Any], *, where: str) -> Spend:
    return Spend(
        total_ms=_optional_int(event, "hop_total_ms", where=where),
        calls=_optional_int(event, "llm_calls", where=where),
        successes=_optional_int(event, "llm_calls_successful", where=where),
        usd=_optional_float(event, "cost_usd_total", where=where),
    )


def read_shadow_report(path: Path) -> ShadowReport:
    """Join the two event types; every unreadable line is a named error, not a skipped row."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        msg = f"log {path} is unreadable: {exc}"
        raise ReportError(msg) from exc

    verdicts: defaultdict[str, dict[BudgetAxis, Verdict]] = defaultdict(dict)
    kinds: dict[str, str] = {}
    spends: dict[str, Spend] = {}
    duplicates = 0

    for lineno, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        where = f"{path}:{lineno}"
        try:
            raw: object = json.loads(line)
        except json.JSONDecodeError as exc:
            msg = f"{where} is not JSON: {exc}"
            raise ReportError(msg) from exc
        event = _require_mapping(raw, what=where)
        name = event.get("event")
        if name not in {_SHADOW_EVENT, _HOPS_EVENT}:
            continue
        task_id = event.get("task_id")
        if not isinstance(task_id, str) or not task_id.strip():
            msg = f"{where} is a {name} event without task_id"
            raise ReportError(msg)
        if name == _HOPS_EVENT:
            if task_id in spends:
                msg = f"{where} repeats the hops event of {task_id!r}; one turn, one event"
                raise ReportError(msg)
            spends[task_id] = _spend_from(event, where=where)
            continue

        axis = _axis(event, where=where)
        if axis in verdicts[task_id]:
            # The guard itself emits once per axis (``slot.reported``); a second line is a
            # duplicated log record. Counted, not averaged into the savings twice.
            duplicates += 1
            continue
        kind = event.get("task_kind")
        kinds[task_id] = kind if isinstance(kind, str) and kind.strip() else _UNKNOWN_INTENT
        verdicts[task_id][axis] = Verdict(
            axis=axis,
            limit=_number(event, "limit", where=where),
            actual=_number(event, "actual", where=where),
        )

    turns = tuple(
        ShadowTurn(
            task_id=task_id,
            task_kind=kinds[task_id],
            verdicts=tuple(rows[axis] for axis in BUDGET_AXES if axis in rows),
            spend=spends.get(task_id, Spend()),
        )
        for task_id, rows in verdicts.items()
    )
    unfinished = tuple(sorted(task_id for task_id in verdicts if task_id not in spends))
    split_field_turns = sum(1 for spend in spends.values() if spend.successes is not None)
    return ShadowReport(
        turns=turns,
        unfinished=unfinished,
        duplicates=duplicates,
        hops_turns=len(spends),
        split_field_turns=split_field_turns,
    )


def _pct(part: int, whole: int) -> str:
    return "n/a" if whole == 0 else f"{100.0 * part / whole:.1f}%"


def report_lines(report: ShadowReport) -> list[str]:
    """The table the decision is read from: per intent, per axis, and the spend it removes."""
    lines = [
        f"shadow-report: {report.hops_turns} turns in the log, {report.cut} would be stopped by enforce "
        f"({_pct(report.cut, report.hops_turns)})",
        "unit: attempts (llm_calls); the guard counts every request",
    ]
    if report.split_field_turns:
        lines.append(f"legacy split: {report.split_field_turns} of {report.hops_turns} turns also log llm_calls_successful")
    if report.unfinished:
        lines.append(
            f"unfinished: {len(report.unfinished)} turns have a verdict but no hops event — "
            "excluded from savings, not counted as zero"
        )
    if report.duplicates:
        lines.append(f"duplicates: {report.duplicates} repeated verdict lines ignored (one stop per axis per turn)")

    header = f"{'intent':<24} {'turns':>6} {'cut':>4} {'calls':>6} {'lat':>5} {'cost':>5} {'saved-calls':>12} {'saved-usd':>10}"
    lines.append(header)
    lines.append("-" * len(header))
    lines.extend(
        f"{row.task_kind:<24} {row.turns:>6} {row.cut:>4} {row.axes['calls']:>6} "
        f"{row.axes['latency']:>5} {row.axes['cost']:>5} {row.saved_calls:>12} {row.saved_usd:>10.6f}"
        for row in report.by_intent()
    )
    return lines


def report_payload(report: ShadowReport) -> dict[str, Any]:
    """The same numbers as JSON, so a decision can cite a file instead of a console."""
    return {
        "mode": "shadow",
        "unit": "attempts",
        "turns_in_log": report.hops_turns,
        "would_stop": report.cut,
        "would_stop_share": None if report.hops_turns == 0 else round(report.cut / report.hops_turns, 4),
        "unfinished": list(report.unfinished),
        "duplicates": report.duplicates,
        "intents": [
            {
                "intent": row.task_kind,
                "turns": row.turns,
                "cut": row.cut,
                "axes": row.axes,
                "saved_calls": row.saved_calls,
                "saved_usd": row.saved_usd,
                "unmeasured": row.unmeasured,
            }
            for row in report.by_intent()
        ],
    }


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="SPEC-007 rollout reports.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--shadow-report", action="store_true", help="what enforce would have cut, per intent and axis")
    parser.add_argument("--input", type=Path, required=True, help="JSONL log (agent.turn.hops + shadow verdicts)")
    parser.add_argument("--json", action="store_true", help="emit the report as JSON instead of a table")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    if not args.shadow_report:  # pragma: no cover — the mode group makes this unreachable
        print("measure-slo: choose a report (--shadow-report)", file=sys.stderr)
        return 2
    try:
        report = read_shadow_report(args.input)
    except ReportError as exc:
        print(f"measure-slo: {exc}", file=sys.stderr)
        return 1

    if not report.turns:
        print(
            f"measure-slo: no {_SHADOW_EVENT} events in {args.input} — shadow traffic has not started, "
            "so there is nothing to decide yet",
            file=sys.stderr,
        )
        return 0

    if args.json:
        print(json.dumps(report_payload(report), ensure_ascii=False, indent=2))
        return 0
    for line in report_lines(report):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
