"""Hot/cold rotation keeps every record and every link (040, ADR 0002).

The chain is the evidence trail: a rotation that drops a record, rewrites a hash or leaves the
boundary unverifiable is worse than no rotation at all. These tests pin the three invariants:

* the cold file is the untouched prefix — it verifies from ``genesis``;
* the hot file is the untouched suffix — its first record links to the cold tail, so the
  boundary verifies with ``verify_chain(anchor=...)``;
* the multiset of events is preserved exactly (nothing lost, nothing duplicated).
"""

from __future__ import annotations

import json

from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from palatium_ai.core.observability.audit import AuditChainLogger
from palatium_ai.core.observability.audit_rotation import (
    AuditRotationRefusedError,
    apply_rotation,
    cold_file_name,
    cold_files_report,
    plan_rotation,
)

_NOW = datetime(2026, 11, 19, 12, 0, 0, tzinfo=UTC)


def _write_chain(path: Path, *, days_ago: list[int]) -> None:
    """Build a real chain: records written by the product writer, one per requested age."""
    logger = AuditChainLogger(file_path=path)
    for index, age in enumerate(days_ago):
        logger.append(
            timestamp=(_NOW - timedelta(days=age)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            conversation_id="conv-1",
            event=f"event_{index}",
            metadata={"index": str(index)},
        )


def _events(path: Path) -> Counter[str]:
    return Counter(json.loads(line)["event"] for line in path.read_text(encoding="utf-8").splitlines() if line.strip())


def _rotate(hot: Path, cold: Path, *, keep_days: int = 90) -> tuple:
    plan = plan_rotation(hot, cold_path=cold, keep_days=keep_days, now=_NOW)
    return plan, apply_rotation(plan)


def test_rotation_moves_the_old_prefix_and_keeps_every_event(tmp_path: Path) -> None:
    hot = tmp_path / "audit-chain.log"
    cold = tmp_path / "archive" / cold_file_name(_NOW)
    _write_chain(hot, days_ago=[400, 300, 200, 10, 1])
    before = _events(hot)

    plan, report = _rotate(hot, cold)
    assert plan.rotate_records == 3
    assert plan.keep_records == 2
    assert report.ok, (report.cold_errors, report.hot_errors)

    # Cold file is the untouched prefix, verifiable from genesis.
    assert AuditChainLogger(file_path=cold).verify_chain() == []
    assert _events(cold) == Counter({"event_0": 1, "event_1": 1, "event_2": 1})

    # Hot file is the untouched suffix, verifiable against the cold tail.
    assert AuditChainLogger(file_path=hot).verify_chain(anchor=plan.anchor_hash) == []
    assert _events(hot) == Counter({"event_3": 1, "event_4": 1})

    # Nothing lost, nothing duplicated.
    assert _events(cold) + _events(hot) == before


def test_the_bytes_of_both_files_are_preserved(tmp_path: Path) -> None:
    """Rotation must not rewrite a single byte: a rewritten record is no longer evidence."""
    hot = tmp_path / "audit-chain.log"
    cold = tmp_path / "cold.log"
    _write_chain(hot, days_ago=[400, 300, 1])
    original = hot.read_text(encoding="utf-8").splitlines()

    plan, report = _rotate(hot, cold)

    assert report.ok, (report.cold_errors, report.hot_errors)
    assert cold.read_text(encoding="utf-8").splitlines() == original[:2]
    assert hot.read_text(encoding="utf-8").splitlines() == original[2:]
    assert plan.anchor_hash == json.loads(original[1])["current_hash"]


def test_nothing_older_than_the_window_changes_nothing(tmp_path: Path) -> None:
    hot = tmp_path / "audit-chain.log"
    _write_chain(hot, days_ago=[5, 2, 1])
    original = hot.read_bytes()

    plan = plan_rotation(hot, cold_path=tmp_path / "archive" / cold_file_name(_NOW), keep_days=90, now=_NOW)
    assert plan.reason == "nothing_to_rotate"
    assert plan.needed is False

    report = apply_rotation(plan)
    assert report.applied is False
    assert hot.read_bytes() == original


def test_an_empty_chain_is_not_a_rotation(tmp_path: Path) -> None:
    hot = tmp_path / "audit-chain.log"
    plan = plan_rotation(hot, cold_path=tmp_path / "cold.log", keep_days=90, now=_NOW)
    assert plan.reason == "empty"
    assert plan.needed is False


def test_a_corrupt_chain_is_never_rotated(tmp_path: Path) -> None:
    """Rotating corruption would move it into the cold file and hide it from the daily check."""
    hot = tmp_path / "audit-chain.log"
    _write_chain(hot, days_ago=[400, 1])
    lines = hot.read_text(encoding="utf-8").splitlines()
    tampered = json.loads(lines[0])
    tampered["event"] = "forged"
    hot.write_text("\n".join([json.dumps(tampered), *lines[1:]]) + "\n", encoding="utf-8")

    with pytest.raises(AuditRotationRefusedError, match="не прошла проверку"):
        plan_rotation(hot, cold_path=tmp_path / "cold.log", keep_days=90, now=_NOW)
    assert not (tmp_path / "cold.log").exists()


def test_an_existing_cold_file_is_never_appended_to(tmp_path: Path) -> None:
    hot = tmp_path / "audit-chain.log"
    cold = tmp_path / "cold.log"
    _write_chain(hot, days_ago=[400, 1])
    cold.write_text("previous rotation\n", encoding="utf-8")

    with pytest.raises(AuditRotationRefusedError, match="уже существует"):
        plan_rotation(hot, cold_path=cold, keep_days=90, now=_NOW)


def test_a_fully_stale_chain_keeps_the_newest_record_hot(tmp_path: Path) -> None:
    """The hot file never becomes empty: an empty file would restart the chain at genesis."""
    hot = tmp_path / "audit-chain.log"
    cold = tmp_path / "cold.log"
    _write_chain(hot, days_ago=[400, 300, 200])

    plan, report = _rotate(hot, cold)
    assert plan.rotate_records == 2
    assert plan.keep_records == 1
    assert report.ok, (report.cold_errors, report.hot_errors)

    hot_lines = [line for line in hot.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(hot_lines) == 1
    assert json.loads(hot_lines[0])["event"] == "event_2"
    assert AuditChainLogger(file_path=hot).verify_chain(anchor=plan.anchor_hash) == []

    # A second rotation right after is a no-op: only one (stale) record is left hot.
    again = plan_rotation(hot, cold_path=tmp_path / "cold2.log", keep_days=90, now=_NOW)
    assert again.reason == "single_record"
    assert again.needed is False


def test_a_record_with_an_unreadable_timestamp_stops_the_prefix(tmp_path: Path) -> None:
    """Fail-closed: a record we cannot date is never moved, so it cannot hide in the cold file."""
    hot = tmp_path / "audit-chain.log"
    logger = AuditChainLogger(file_path=hot)
    for index, ts in enumerate(["not-a-date", (_NOW - timedelta(days=400)).strftime("%Y-%m-%dT%H:%M:%SZ")]):
        logger.append(timestamp=ts, conversation_id="c", event=f"e{index}")

    plan = plan_rotation(hot, cold_path=tmp_path / "cold.log", keep_days=90, now=_NOW)
    assert plan.rotate_records == 0
    assert plan.reason == "nothing_to_rotate"


def test_cold_files_report_flags_files_past_retention(tmp_path: Path) -> None:
    """Deletion is an ops decision (7 years, 040); the report only measures."""
    old = tmp_path / "audit-chain.20190101T000000Z.cold.log"
    fresh = tmp_path / "audit-chain.20261101T000000Z.cold.log"
    old.write_text("{}\n", encoding="utf-8")
    fresh.write_text("{}\n", encoding="utf-8")

    report = cold_files_report(tmp_path, now=_NOW)

    assert [entry["file"] for entry in report] == [str(old), str(fresh)]
    assert [entry["past_retention"] for entry in report] == [True, False]
    assert old.exists()
