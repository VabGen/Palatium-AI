"""S4: the repeat series must be a reading of the log, not a memory of a run.

``scripts/repeat_series_report.py`` is loaded as the file it is (``scripts/`` is not an
importable package) so the test and the operator run the same code. The two regressions this
guards are the ways such a report becomes fiction: a missing field averaged as zero, and a
pre-S2 window (neighbour-only fuse) compared with a post-S2 one (pair fuse).
"""

from __future__ import annotations

import importlib.util
import json
import sys

from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING

import pytest

from palatium_ai.application.orchestration.repeat_report import (
    RepeatSeriesError,
    report_lines,
    summarize_repeat_series,
)
from tests.support.invariants import REPO_ROOT

if TYPE_CHECKING:
    from collections.abc import Sequence

_SCRIPT = REPO_ROOT / "scripts" / "repeat_series_report.py"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("repeat_series_report", _SCRIPT)
    assert spec is not None, f"cannot load {_SCRIPT}"
    assert spec.loader is not None, f"cannot load {_SCRIPT}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


script = _load_script()


def _writer(thread_id: str, *, streak: int = 1, pairs: int = 0, stage: str = "final") -> dict[str, object]:
    return {
        "event": "answer.writer",
        "stage": stage,
        "thread_id": thread_id,
        "answer_hash": "0123456789abcdef",
        "answer_chars": 124,
        "identical_streak": streak,
        "same_input": True,
        "same_ask_repeats": pairs,
    }


def _check(thread_id: str, *, blocked: bool) -> dict[str, object]:
    return {"event": "answer.repeat_check", "thread_id": thread_id, "blocked": blocked}


def _write(tmp_path: Path, records: Sequence[dict[str, object]]) -> Path:
    path = tmp_path / "app.jsonl"
    path.write_text("\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n", encoding="utf-8")
    return path


# ── summarising ─────────────────────────────────────────────────────────────────────────


def test_one_thread_counts_answers_repeats_and_admissions() -> None:
    rows = summarize_repeat_series(
        [
            _writer("thread-a", streak=1),
            _writer("thread-a", stage="decision"),  # before the answer exists: no digest
            _writer("thread-a", streak=2, pairs=1),
            _writer("thread-a", streak=1, pairs=1),  # the admission: not adjacent, still stuck
            _check("thread-a", blocked=True),
            _check("thread-a", blocked=False),
            _writer("thread-b", streak=3),
            _check("thread-b", blocked=True),
        ]
    )

    by_thread = {row.thread_id: row for row in rows}
    a = by_thread["thread-a"]
    assert (a.answers, a.repeated, a.longest_streak, a.stuck, a.admissions) == (3, 1, 2, 2, 1)
    b = by_thread["thread-b"]
    assert (b.answers, b.repeated, b.longest_streak, b.stuck, b.admissions) == (1, 1, 3, 0, 1)


def test_a_pre_s2_window_is_refused_rather_than_averaged() -> None:
    """The neighbour-only fuse had no ``same_ask_repeats``; its numbers are another unit."""
    legacy = _writer("thread-a")
    legacy.pop("same_ask_repeats")

    with pytest.raises(RepeatSeriesError, match="same_ask_repeats"):
        summarize_repeat_series([legacy])


def test_a_missing_digest_field_is_an_error_not_a_zero() -> None:
    broken = _writer("thread-a")
    broken.pop("identical_streak")

    with pytest.raises(RepeatSeriesError, match="identical_streak"):
        summarize_repeat_series([broken])


def test_a_boolean_in_a_count_column_is_refused() -> None:
    """``bool`` is an ``int`` in Python: True must not pass as one repeated answer."""
    broken = _writer("thread-a")
    broken["identical_streak"] = True

    with pytest.raises(RepeatSeriesError, match="identical_streak"):
        summarize_repeat_series([broken])


def test_no_measurement_prints_no_data_not_zeroes() -> None:
    lines = report_lines(())

    assert lines == ["repeat-series: no_data — no answer.writer stage=final events in the window"]


# ── the operator command ───────────────────────────────────────────────────────────────


def test_the_command_prints_a_total_and_exits_zero(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = _write(tmp_path, [_writer("thread-a", streak=2, pairs=1), _check("thread-a", blocked=True)])

    assert script.main(["--input", str(path)]) == 0
    output = capsys.readouterr().out
    assert "TOTAL" in output
    assert "thread-a" in output
    assert "0123456789abcdef" not in output, "the digest is the join key of the log, not the report"


def test_the_command_refuses_a_window_it_cannot_measure(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = _write(tmp_path, [{"event": "other.event", "thread_id": "thread-a"}])

    assert script.main(["--input", str(path)]) == 1
    assert "no answer.writer" in capsys.readouterr().err


def test_the_command_refuses_a_decision_only_window(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A thread with only decision lines answered nothing — that is not a zero-repeat turn."""
    path = _write(tmp_path, [_writer("thread-a", stage="decision")])

    assert script.main(["--input", str(path)]) == 1
    assert "nothing to measure" in capsys.readouterr().err
