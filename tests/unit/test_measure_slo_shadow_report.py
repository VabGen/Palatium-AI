"""SPEC-007 §5 — the shadow report must be arithmetic over the log, never a recollection.

The rollout decision («срезать ли ход на document_analysis») is read from this table, so the
table's two failure modes matter more than its formatting: a turn that has a verdict but no
totals being counted as zero spend, and a duplicated verdict line being double-counted.
"""

from __future__ import annotations

import importlib.util
import json
import sys

from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING

from tests.support.invariants import REPO_ROOT

if TYPE_CHECKING:
    import pytest

_SCRIPT = REPO_ROOT / "scripts" / "measure_slo.py"


def _load_report() -> ModuleType:
    spec = importlib.util.spec_from_file_location("measure_slo", _SCRIPT)
    assert spec is not None, f"cannot load {_SCRIPT}"
    assert spec.loader is not None, f"cannot load {_SCRIPT}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


measure_slo = _load_report()


def _hops(task_id: str, *, calls: int, usd: float, successes: int | None = None) -> dict[str, object]:
    event: dict[str, object] = {
        "event": "agent.turn.hops",
        "task_id": task_id,
        "hop_total_ms": 30_000,
        "llm_calls": calls,
        "cost_usd_total": usd,
    }
    if successes is not None:
        event["llm_calls_successful"] = successes
    return event


def _verdict(task_id: str, *, axis: str, kind: str, limit: float, actual: float) -> dict[str, object]:
    return {
        "event": "turn.budget.would_exhaust",
        "task_id": task_id,
        "axis": axis,
        "task_kind": kind,
        "limit": limit,
        "actual": actual,
    }


#: Four turns: one docs turn stopped on calls, one on latency+cost, a social turn with no
#: verdict, and a legal turn whose verdict has no hops event (crashed before the totals).
_LOG: tuple[dict[str, object], ...] = (
    _hops("task-docs-a", calls=15, usd=0.0589, successes=13),
    _verdict("task-docs-a", axis="calls", kind="document_analysis", limit=6.0, actual=6.0),
    _hops("task-docs-b", calls=9, usd=0.03),
    _verdict("task-docs-b", axis="latency", kind="document_analysis", limit=25_000.0, actual=25_400.0),
    _verdict("task-docs-b", axis="cost", kind="document_analysis", limit=0.03, actual=0.02),
    _hops("task-social", calls=1, usd=0.0001),
    _verdict("task-legal", axis="calls", kind="legal_compliance", limit=6.0, actual=6.0),
)


def _write_log(tmp_path: Path, lines: tuple[dict[str, object], ...] = _LOG) -> Path:
    path = tmp_path / "hops.jsonl"
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    return path


def _report(tmp_path: Path, lines: tuple[dict[str, object], ...] = _LOG) -> object:
    return measure_slo.read_shadow_report(_write_log(tmp_path, lines))


def test_the_report_joins_verdicts_to_what_was_spent(tmp_path: Path) -> None:
    payload = measure_slo.report_payload(_report(tmp_path))

    assert payload["turns_in_log"] == 3
    assert payload["would_stop"] == 3, "three turns carry a verdict (one of them unfinished)"
    by_intent = {row["intent"]: row for row in payload["intents"]}
    docs = by_intent["document_analysis"]
    assert docs["turns"] == 2
    assert docs["axes"] == {"calls": 1, "latency": 1, "cost": 1}
    # calls: 15 attempts against a stop at 6 → 9 requests that enforce would not have sent.
    assert docs["saved_calls"] == 9
    # cost: spent 0.03 up to a stop at 0.02 → 0.01 it would have saved; the calls turn
    # contributed nothing on that axis, so the sum is not 0.0589 - 0.02.
    assert docs["saved_usd"] == 0.01


def test_an_unfinished_turn_is_reported_not_counted_as_zero(tmp_path: Path) -> None:
    report = _report(tmp_path)

    assert report.unfinished == ("task-legal",)
    legal = next(row for row in report.by_intent() if row.task_kind == "legal_compliance")
    assert legal.unmeasured == 1, "a crashed turn is not a turn that spent nothing"
    assert legal.saved_calls == 0


def test_a_repeated_verdict_line_is_counted_once(tmp_path: Path) -> None:
    """The guard emits once per axis; a second line is a duplicated record, not a second stop."""
    lines = (*_LOG, _verdict("task-docs-a", axis="calls", kind="document_analysis", limit=6.0, actual=6.0))

    report = _report(tmp_path, lines)

    assert report.duplicates == 1
    docs = next(row for row in report.by_intent() if row.task_kind == "document_analysis")
    assert docs.axes["calls"] == 1
    assert docs.saved_calls == 9


def test_a_hop_event_without_the_numbers_does_not_become_zero(tmp_path: Path) -> None:
    lines = (
        {"event": "agent.turn.hops", "task_id": "task-a", "hop_total_ms": 1_000, "cost_usd_total": 0.01},
        _verdict("task-a", axis="calls", kind="document_analysis", limit=6.0, actual=6.0),
    )

    payload = measure_slo.report_payload(_report(tmp_path, lines))

    docs = payload["intents"][0]
    assert docs["saved_calls"] == 0
    assert docs["unmeasured"] == 1


def test_the_table_names_every_axis_and_the_saved_spend(tmp_path: Path) -> None:
    lines = measure_slo.report_lines(_report(tmp_path))

    header = next(line for line in lines if line.startswith("intent"))
    for column in ("intent", "turns", "cut", "calls", "lat", "cost", "saved-calls", "saved-usd"):
        assert column in header
    assert any(line.startswith("document_analysis") and " 9 " in line for line in lines)
    assert "unfinished: 1 turns" in "\n".join(lines)


def test_an_unknown_axis_is_a_named_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = _verdict("task-a", axis="tokens", kind="document_analysis", limit=1.0, actual=2.0)

    code = measure_slo.main(["--shadow-report", "--input", str(_write_log(tmp_path, (bad,)))])

    assert code == 1
    assert "axis must be one of" in capsys.readouterr().err


def test_a_log_without_shadow_traffic_is_a_fact_not_a_crash(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    lines = (_hops("task-a", calls=3, usd=0.01),)

    code = measure_slo.main(["--shadow-report", "--input", str(_write_log(tmp_path, lines))])

    assert code == 0
    assert "shadow traffic has not started" in capsys.readouterr().err


def test_json_mode_emits_the_same_numbers(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = measure_slo.main(["--shadow-report", "--input", str(_write_log(tmp_path)), "--json"])

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["mode"] == "shadow"
    assert payload["unit"] == "attempts"
    assert payload["intents"][0]["intent"] == "document_analysis"
