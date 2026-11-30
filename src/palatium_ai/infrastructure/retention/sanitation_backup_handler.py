# src/palatium_ai/infrastructure/retention/sanitation_backup_handler.py

"""Retention for sanitation backups: rotate by the timestamp **in the file name**.

Why the name and not the content
--------------------------------
A sanitation backup is a verbatim copy of the rows the operator asked to delete — the most
sensitive artifact this system writes outside the database. A retention sweep that opens
every file to read a timestamp inside it makes the *deleter* parse (and deserialize) user
replicas, and one corrupt file would then either abort the sweep or be skipped forever.
The writer already puts an immutable UTC stamp first in the name
(``YYYYmmddTHHMMSSZ-<index>-<thread>.json``), so rotation can be decided from the directory
entry alone. A file whose name does not carry a parseable stamp is **never** deleted: it is
counted as ``unparsed`` and left for a human, because guessing "it is probably old" is how
the one file a human still needs disappears.

Window: ``RETENTION_SESSION_DAYS`` (``RetentionWindows.session_days``) — the same clock that
reclaims transcripts. A backup must outlive the review it enables, not forever; a dedicated
knob would be a second number nobody rotates.
"""

from __future__ import annotations

import asyncio
import re

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from palatium_ai.domain.policies.retention import RetentionClass
from palatium_ai.domain.ports.retention import RetentionClassReport

if TYPE_CHECKING:
    from palatium_ai.domain.policies.retention import RetentionWindows

#: ``$HOME/.palatium/...`` — outside the git worktree on purpose: a backup written into
#: ``artifacts/`` is one ``git add -A`` away from being published, and on a developer box it
#: is often inside a OneDrive-synced profile (see ``assert_backup_dir_allowed``).
DEFAULT_SANITATION_BACKUP_DIR = Path.home() / ".palatium" / "sanitation-backup"

#: Writer format: ``<stamp>-<index:03d>-<safe_thread>.json``. The whole name is matched, so
#: a hand-made ``notes.json`` in the same directory is not mistaken for a backup.
_BACKUP_NAME = re.compile(r"^(?P<stamp>\d{8}T\d{6}Z)-\d{3}-[A-Za-z0-9._-]+\.json$")
_STAMP_FORMAT = "%Y%m%dT%H%M%SZ"

_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def backup_file_stamp(name: str) -> datetime | None:
    """UTC stamp encoded in a backup file name, or ``None`` when the name is not ours."""
    match = _BACKUP_NAME.match(name)
    if match is None:
        return None
    try:
        # ``fromisoformat`` understands the writer's compact basic-ISO form and its ``Z``
        # suffix, and returns a tz-aware UTC value — no naive datetime to guess about.
        parsed = datetime.fromisoformat(match.group("stamp"))
    except ValueError:
        # ``20261332T...`` matches the regex but is not a date: treat it as unparsed, never
        # as "very old" or "very new".
        return None
    return parsed.astimezone(UTC)


def sanitation_backup_name(*, now: datetime, index: int, thread_id: str) -> str:
    """Canonical name for a new backup file (the writer and the sweeper share one format)."""
    stamp = now.astimezone(UTC).strftime(_STAMP_FORMAT)
    safe_thread = _UNSAFE_NAME.sub("_", thread_id)[:64]
    return f"{stamp}-{index:03d}-{safe_thread}.json"


def assert_backup_dir_allowed(
    backup_dir: Path,
    *,
    repo_root: Path,
    allow_in_repo: bool = False,
    home: Path | None = None,
) -> None:
    """Refuse a backup directory inside the git worktree or a OneDrive-synced profile.

    Two different risks, one answer:

    * **worktree** — the backup is verbatim user text; a stray ``git add -A`` publishes it.
    * **OneDrive** — the file leaves the machine to a third-party sync service, which the
      data-minimisation rules forbid without an explicit owner decision.

    ``--allow-in-repo`` is the explicit operator override (a throwaway drill directory, a
    review sandbox). It is a flag, not an env var: an env default would re-enable the risky
    path silently for every run.
    """
    if allow_in_repo:
        return
    resolved = backup_dir.expanduser().resolve()
    repo = repo_root.expanduser().resolve()
    if resolved == repo or repo in resolved.parents:
        msg = f"backup dir {resolved} is inside the worktree {repo}; choose a path outside the repository or pass --allow-in-repo"
        raise ValueError(msg)
    home_dir = (home or Path.home()).expanduser().resolve()
    for part in resolved.parts:
        lowered = part.lower()
        if lowered.startswith("onedrive"):
            msg = (
                f"backup dir {resolved} is inside a OneDrive-synced folder ({part}); "
                "choose a local, non-synced path or pass --allow-in-repo"
            )
            raise ValueError(msg)
    if home_dir.name.lower().startswith("onedrive") and home_dir in resolved.parents:
        msg = f"backup dir {resolved} is inside a OneDrive home profile; pass --allow-in-repo to override"
        raise ValueError(msg)


class SanitationBackupRetentionHandler:
    """Delete sanitation backup files older than the session window, by name only."""

    retention_class: RetentionClass = "sanitation_backup"

    def __init__(
        self,
        *,
        windows: RetentionWindows,
        backup_dir: Path = DEFAULT_SANITATION_BACKUP_DIR,
        now: datetime | None = None,
    ) -> None:
        self._windows = windows
        self._backup_dir = backup_dir
        self._now = now

    def _cutoff(self) -> datetime:
        now = self._now or datetime.now(UTC)
        return now - timedelta(days=self._windows.session_days)

    def _scan(self) -> tuple[list[tuple[datetime, Path]], int]:
        """Return ``(candidates oldest-first, unparsed count)`` — no file is opened."""
        if not self._backup_dir.is_dir():
            return [], 0
        candidates: list[tuple[datetime, Path]] = []
        unparsed = 0
        for entry in self._backup_dir.iterdir():
            if not entry.is_file():
                continue
            stamp = backup_file_stamp(entry.name)
            if stamp is None:
                unparsed += 1
                continue
            candidates.append((stamp, entry))
        candidates.sort(key=lambda item: (item[0], item[1].name))
        return candidates, unparsed

    async def plan(self, *, limit: int) -> RetentionClassReport:
        cutoff = self._cutoff()
        candidates, unparsed = await asyncio.to_thread(self._scan)
        due = sum(1 for stamp, _ in candidates if stamp < cutoff)
        return RetentionClassReport(
            retention_class=self.retention_class,
            action="delete",
            candidates=due,
            detail=(f"window_days={self._windows.session_days};unparsed={unparsed};scanned={len(candidates)};batch_cap={limit}"),
        )

    async def execute(self, *, limit: int) -> RetentionClassReport:
        cutoff = self._cutoff()
        batch = max(1, min(limit, self._windows.batch_size))
        candidates, unparsed = await asyncio.to_thread(self._scan)
        due = [(stamp, path) for stamp, path in candidates if stamp < cutoff]
        acted = 0
        failed = 0
        for _, path in due[:batch]:
            try:
                await asyncio.to_thread(path.unlink)
            except OSError:
                failed += 1
                continue
            acted += 1
        return RetentionClassReport(
            retention_class=self.retention_class,
            action="delete",
            candidates=len(due),
            acted=acted,
            failed=failed,
            detail=(f"window_days={self._windows.session_days};unparsed={unparsed};scanned={len(candidates)};batch_cap={batch}"),
        )


__all__ = [
    "DEFAULT_SANITATION_BACKUP_DIR",
    "SanitationBackupRetentionHandler",
    "assert_backup_dir_allowed",
    "backup_file_stamp",
    "sanitation_backup_name",
]
