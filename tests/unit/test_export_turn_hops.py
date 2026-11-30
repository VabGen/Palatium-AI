"""The §8 exporter: measurements from the log, labels from a decision file, no guesses.

``scripts/export_turn_hops.py`` is loaded as the file it is (``scripts/`` is not an
importable package) so the test and the operator run the same code. The regressions this
guards are the two ways such a table becomes fiction: a snapshot that still carries
identifiers, and a verdict that was copied by hand instead of computed by the table.
"""

from __future__ import annotations

import importlib.util
import json
import sys

from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING

from palatium_ai.application.orchestration.turn_budget import load_turn_hop_fixture
from tests.support.invariants import REPO_ROOT

if TYPE_CHECKING:
    import pytest

_SCRIPT = REPO_ROOT / "scripts" / "export_turn_hops.py"


def _load_exporter() -> ModuleType:
    spec = importlib.util.spec_from_file_location("export_turn_hops", _SCRIPT)
    assert spec is not None, f"cannot load {_SCRIPT}"
    assert spec.loader is not None, f"cannot load {_SCRIPT}"
    module = importlib.util.module_from_spec(spec)
    # ``dataclasses`` resolves the module through ``sys.modules`` while decorating.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


exporter = _load_exporter()

#: Two turns: one over its ceiling (social: 4 calls — over the ADR 0020 ceiling of 3,
#: which the R1 reserve raised from 2 to leave room for one retry; 11 s) and one inside
#: (work: 4 calls against knowledge_request's 6).
_LOG_LINES: tuple[dict[str, object], ...] = (
    {
        "event": "agent.turn.hops",
        "task_id": "task-a1",
        "thread_id": "thread-secret",
        "trace_id": "trace-secret",
        "hop_total_ms": 11_368,
        "llm_calls": 4,
        "cost_usd_total": 0.001406,
        "hop_ms": {"intent_classifier": 1952, "formatter": 2098},
    },
    {"event": "agent.turn.classification", "task_id": "task-a1", "thread_id": "thread-secret"},
    {
        "event": "agent.turn.hops",
        "task_id": "task-b1",
        "thread_id": "thread-secret",
        "trace_id": "trace-secret",
        "hop_total_ms": 8_893,
        "llm_calls": 4,
        "cost_usd_total": 0.014104,
        "hop_ms": {"researcher": 3000},
    },
)


def _label(task_id: str, case_id: str, observed_kind: str, target_intent: str) -> dict[str, object]:
    """One decision row: the log's fact plus the owner's target, side by side."""
    return {
        "task_id": task_id,
        "case_id": case_id,
        "observed_kind": observed_kind,
        "target_intent": target_intent,
    }


_LABELS: dict[str, object] = {
    "baseline": "pre-fix",
    "cases": [
        _label("task-a1", "social_01", "social_conversation", "social_conversation"),
        _label("task-b1", "work_01", "knowledge_request", "knowledge_request"),
    ],
}


def _write_log(tmp_path: Path, lines: tuple[dict[str, object], ...] = _LOG_LINES) -> Path:
    path = tmp_path / "hops.jsonl"
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    return path


def _write_labels(tmp_path: Path, payload: dict[str, object] = _LABELS) -> Path:
    path = tmp_path / "labels.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _run(
    tmp_path: Path,
    out: Path,
    *extra: str,
    log: Path | None = None,
    labels: Path | None = None,
    unit: str = "successful_calls",
) -> int:
    return exporter.main(
        [
            "--input",
            str(log or _write_log(tmp_path)),
            "--labels",
            str(labels or _write_labels(tmp_path)),
            "--out",
            str(out),
            "--date",
            "2026-11-19",
            "--unit",
            unit,
            *extra,
        ]
    )


def test_dry_run_prints_every_verdict_and_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "fixture.json"

    code = _run(tmp_path, out, "--dry-run")

    assert code == 0
    captured = capsys.readouterr()
    assert "social_01" in captured.out
    assert "FAIL calls,latency" in captured.out
    assert "work_01" in captured.out
    assert "total=2 passed=1 failed=1" in captured.out
    assert not out.exists()


def test_export_writes_a_scrubbed_fixture_the_gate_can_load(tmp_path: Path) -> None:
    out = tmp_path / "fixture.json"

    assert _run(tmp_path, out) == 0

    text = out.read_text(encoding="utf-8")
    assert "task-a1" not in text
    assert "thread-secret" not in text
    assert "trace-secret" not in text

    fixture = load_turn_hop_fixture(out)
    assert fixture.meta.unit == "successful_calls"
    assert "legacy event" in fixture.meta.unit_note
    assert fixture.meta.scrubbed is True
    assert [case.case_id for case in fixture.cases] == ["social_01", "work_01"]
    assert fixture.cases[0].fail == ("calls", "latency")
    assert fixture.cases[1].fail == ()


def test_the_attempts_unit_reads_the_attempt_column(tmp_path: Path) -> None:
    """§10 п.4 (b): a post-guard log carries both axes, and ``--unit`` decides which one a
    snapshot records — the two are never merged or silently swapped for each other.
    """
    split = tuple({**line, "llm_calls": 3, "llm_calls_successful": 1} for line in _LOG_LINES)
    log = _write_log(tmp_path, split)
    out = tmp_path / "fixture.json"

    assert _run(tmp_path, out, log=log, unit="all_llm_calls") == 0

    fixture = load_turn_hop_fixture(out)
    assert fixture.meta.unit == "all_llm_calls"
    assert "attempts" in fixture.meta.unit_note
    assert [case.calls for case in fixture.cases] == [3, 3]


def test_a_successful_calls_snapshot_prefers_the_split_column(tmp_path: Path) -> None:
    split = tuple({**line, "llm_calls": 3, "llm_calls_successful": 1} for line in _LOG_LINES)
    log = _write_log(tmp_path, split)
    out = tmp_path / "fixture.json"

    assert _run(tmp_path, out, log=log) == 0

    fixture = load_turn_hop_fixture(out)
    assert fixture.meta.unit == "successful_calls"
    assert "usage sample" in fixture.meta.unit_note
    assert [case.calls for case in fixture.cases] == [1, 1]


def test_a_log_mixing_pre_and_post_fix_events_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """One snapshot, one axis. Half a log from each meter is two baselines glued together."""
    mixed = (_LOG_LINES[0], {**_LOG_LINES[2], "llm_calls_successful": 2})
    log = _write_log(tmp_path, mixed)

    code = _run(tmp_path, tmp_path / "fixture.json", log=log)

    assert code == 1
    assert "mixes measurement units" in capsys.readouterr().err


def test_a_baseline_is_evidence_and_is_never_overwritten(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "fixture.json"
    out.write_text("{}", encoding="utf-8")

    code = _run(tmp_path, out)

    assert code == 1
    assert out.read_text(encoding="utf-8") == "{}"
    assert "not rewritten" in capsys.readouterr().err


def test_a_partial_hops_event_is_refused_instead_of_measured_as_zero(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    partial = tuple({key: value for key, value in line.items() if key != "hop_total_ms"} for line in _LOG_LINES)
    log = _write_log(tmp_path, partial)

    code = _run(tmp_path, tmp_path / "fixture.json", log=log)

    assert code == 1
    assert "hop_total_ms" in capsys.readouterr().err


def test_a_log_without_hops_events_is_refused(tmp_path: Path) -> None:
    log = _write_log(tmp_path, ({"event": "agent.turn.classification", "task_id": "task-a1"},))

    assert _run(tmp_path, tmp_path / "fixture.json", log=log) == 1


def test_a_label_without_a_measurement_is_refused(tmp_path: Path) -> None:
    labels = _write_labels(
        tmp_path,
        {
            "baseline": "pre-fix",
            "cases": [_label("missing", "ghost_01", "social_conversation", "social_conversation")],
        },
    )

    assert _run(tmp_path, tmp_path / "fixture.json", labels=labels) == 1


def test_a_label_that_is_not_a_closed_value_is_refused(tmp_path: Path) -> None:
    labels = _write_labels(
        tmp_path,
        {
            "baseline": "pre-fix",
            "cases": [_label("task-a1", "social_01", "social_conversation", "document")],
        },
    )

    assert _run(tmp_path, tmp_path / "fixture.json", labels=labels) == 1


def test_duplicate_case_ids_are_refused(tmp_path: Path) -> None:
    labels = _write_labels(
        tmp_path,
        {
            "baseline": "pre-fix",
            "cases": [
                _label("task-a1", "same", "social_conversation", "social_conversation"),
                _label("task-b1", "same", "knowledge_request", "knowledge_request"),
            ],
        },
    )

    assert _run(tmp_path, tmp_path / "fixture.json", labels=labels) == 1
