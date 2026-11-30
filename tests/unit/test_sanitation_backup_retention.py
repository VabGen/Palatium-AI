"""Sanitation backup retention: rotate by the name stamp, never by file content.

A sanitation backup is a verbatim copy of deleted user text. The sweeper decides from the
directory entry alone (the writer puts an immutable UTC stamp first), so rotation never
deserializes a user replica and one corrupt file cannot abort the pass. Names it cannot
parse are counted and left for a human — "probably old" is not a deletion reason.
"""

from __future__ import annotations

import asyncio

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from palatium_ai.domain.memory.turns import DialogTurn
from palatium_ai.domain.policies.history_sanitation import SanitationDecision, SanitationRemoval, ThreadSanitationPlan
from palatium_ai.domain.policies.retention import RetentionWindows
from palatium_ai.infrastructure.memory.sanitation_backup import write_sanitation_backup
from palatium_ai.infrastructure.retention.sanitation_backup_handler import (
    SanitationBackupRetentionHandler,
    assert_backup_dir_allowed,
    backup_file_stamp,
    sanitation_backup_name,
)

_NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
_WINDOWS = RetentionWindows(session_days=30)
_REPO = Path("D:/project/palatium-ai")


def _name(days_ago: int, *, index: int = 0) -> str:
    return sanitation_backup_name(
        now=_NOW - timedelta(days=days_ago),
        index=index,
        thread_id="thread-1",
    )


def test_stamp_parses_only_writer_format() -> None:
    parsed = backup_file_stamp(_name(0))
    assert parsed == _NOW

    assert backup_file_stamp("notes.json") is None
    assert backup_file_stamp("20261127T120000Z-notes.json") is None
    # Regex-shaped but not a date: unparsed, never "ancient" or "future".
    assert backup_file_stamp("20261332T120000Z-000-thread.json") is None


@pytest.mark.asyncio()
async def test_execute_deletes_only_due_files_and_never_opens_content(tmp_path: Path) -> None:
    old = tmp_path / _name(31)
    fresh = tmp_path / _name(1)
    unparsed = tmp_path / "notes.json"
    invalid_date = tmp_path / "20261332T120000Z-000-thread.json"
    for path in (old, fresh, unparsed, invalid_date):
        path.write_text('{"thread_id": "secret"}', encoding="utf-8")

    handler = SanitationBackupRetentionHandler(windows=_WINDOWS, backup_dir=tmp_path, now=_NOW)
    report = await handler.execute(limit=50)

    assert report.candidates == 1
    assert report.acted == 1
    assert not old.exists()
    assert fresh.exists()
    assert unparsed.exists()
    assert invalid_date.exists()
    assert "unparsed=2" in report.detail


@pytest.mark.asyncio()
async def test_plan_is_read_only_and_counts_due(tmp_path: Path) -> None:
    for days_ago in (31, 40, 5):
        (tmp_path / _name(days_ago, index=days_ago)).write_text("{}", encoding="utf-8")

    handler = SanitationBackupRetentionHandler(windows=_WINDOWS, backup_dir=tmp_path, now=_NOW)
    report = await handler.plan(limit=50)

    assert report.candidates == 2
    assert report.acted == 0
    assert len(await asyncio.to_thread(lambda: list(tmp_path.iterdir()))) == 3


@pytest.mark.asyncio()
async def test_execute_is_capped_oldest_first(tmp_path: Path) -> None:
    for days_ago in (31, 40, 50):
        (tmp_path / _name(days_ago, index=days_ago)).write_text("{}", encoding="utf-8")

    handler = SanitationBackupRetentionHandler(windows=_WINDOWS, backup_dir=tmp_path, now=_NOW)
    report = await handler.execute(limit=1)

    assert report.candidates == 3
    assert report.acted == 1
    assert not (tmp_path / _name(50, index=50)).exists()
    assert (tmp_path / _name(31, index=31)).exists()


@pytest.mark.asyncio()
async def test_missing_directory_is_a_measured_zero(tmp_path: Path) -> None:
    handler = SanitationBackupRetentionHandler(
        windows=_WINDOWS,
        backup_dir=tmp_path / "absent",
        now=_NOW,
    )

    report = await handler.execute(limit=10)

    assert report.candidates == 0
    assert report.acted == 0


def test_writer_and_sweeper_agree_on_the_name(tmp_path: Path) -> None:
    """A writer name the sweeper cannot parse would leak a backup forever."""
    turn = DialogTurn(id=uuid4(), thread_id="thread-1", role="user", content="x", seq=0)
    plan = ThreadSanitationPlan(
        thread_id="thread-1",
        removals=(
            SanitationRemoval(
                turn=turn,
                decision=SanitationDecision(seq=0, role="user", reason="service_marker", unit="block", chars=1),
            ),
        ),
    )

    written = write_sanitation_backup(
        [plan],
        backup_dir=tmp_path,
        registry_path=Path("registry.json"),
        now=_NOW,
    )

    assert len(written) == 1
    assert written[0].name == _name(0)
    assert backup_file_stamp(written[0].name) == _NOW


def test_backup_dir_guard_refuses_worktree_and_onedrive() -> None:
    with pytest.raises(ValueError, match="worktree"):
        assert_backup_dir_allowed(_REPO / "artifacts", repo_root=_REPO)

    with pytest.raises(ValueError, match="OneDrive"):
        assert_backup_dir_allowed(
            Path("C:/Users/user/OneDrive - Company/backups"),
            repo_root=_REPO,
            home=Path("C:/Users/user"),
        )

    # Explicit operator override and a plain local path are both allowed.
    assert_backup_dir_allowed(_REPO / "artifacts", repo_root=_REPO, allow_in_repo=True)
    assert_backup_dir_allowed(Path("D:/backups/sanitation"), repo_root=_REPO, home=Path("C:/Users/user"))
