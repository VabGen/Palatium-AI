"""The hook audit chain and the product audit chain are one chain (040, 020).

Both writers append to ``audit-chain.log``; ``scripts/verify_audit_chain.py`` walks the file
with the **product** formula. If the hook formula drifts by one byte, every hook record reads
as «hash mismatch» — an apparent tamper that is really a formatting bug. That is exactly what
happened (59 errors on the live chain: the hook hashed ``prev + sha256(sorted_json)``).

These tests pin three things:

* both implementations produce the same hash for the same payload (parity);
* the product verifier accepts a chain written entirely by the hook (end-to-end);
* the two writers share **one** interprocess lock, and that lock dies with its holder.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys

from pathlib import Path
from typing import Any

import pytest

from palatium_ai.core.observability.audit import (
    AuditChainLogger,
    AuditWriteDegradedError,
    _cross_process_lock,
    chain_lock_path as audit_chain_lock_path,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_HOOKS_DIR = _REPO_ROOT / ".cursor" / "hooks"
if str(_HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(_HOOKS_DIR))

from lib import audit_chain  # noqa: E402  # hooks dir is not a package

#: Private by design (callers must not lock the chain ad hoc); the test pins the protocol.
product_lock = _cross_process_lock


@pytest.fixture(autouse=True)
def _isolated_chain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Never append to the repository's real chain from a test."""
    monkeypatch.setenv("AUDIT_LOG_FILE", str(tmp_path / "audit-chain.log"))


def _chain_file() -> Path:
    """The chain the hook lib is currently pointed at (set by the fixture)."""
    return Path(os.environ["AUDIT_LOG_FILE"])


def _records(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_hook_and_product_compute_the_same_hash() -> None:
    """One vector, two implementations — the formula is the contract, not the file layout."""
    timestamp = "2026-11-19T00:00:00Z"
    previous = "genesis"
    metadata = {"command": "git push --force", "reason": "force-push"}

    hook_hash = audit_chain.chain_hash(
        previous,
        audit_chain.canonical_payload(
            timestamp=timestamp,
            conversation_id="conv-1",
            event="shell_command_gated",
            metadata=metadata,
        ),
    )

    product = AuditChainLogger(file_path=Path("unused.log"))
    product_hash = product._compute_current_hash(
        previous,
        product._canonical_payload(
            timestamp=timestamp,
            conversation_id="conv-1",
            event="shell_command_gated",
            metadata=metadata,
        ),
    )

    assert hook_hash == product_hash


def test_product_verifier_accepts_a_chain_written_by_the_hook() -> None:
    """End-to-end: three hook records, zero verifier errors."""
    for index in range(3):
        record = audit_chain.append_event(
            "shell_command_gated",
            {"command": f"git commit --no-verify #{index}", "permission": "deny"},
            conversation_id="conv-1",
        )
        assert record is not None

    chain = _chain_file()
    assert AuditChainLogger(file_path=chain).verify_chain() == []

    parsed = _records(chain)
    assert parsed[0]["previous_hash"] == audit_chain.GENESIS_HASH
    assert parsed[1]["previous_hash"] == parsed[0]["current_hash"]
    assert parsed[0]["conversation_id"] == "conv-1"
    # Metadata is string-only: the product model declares dict[str, str] and the verifier
    # re-derives the payload from the file, so a non-string value would break the hash.
    assert parsed[0]["metadata"] == {"command": "git commit --no-verify #0", "permission": "deny"}


def test_metadata_values_are_stringified_and_none_is_dropped() -> None:
    audit_chain.append_event("session_stop", {"loop_count": 0, "status": None}, conversation_id="conv-1")

    chain = _chain_file()
    parsed = _records(chain)[0]
    assert parsed["metadata"] == {"loop_count": "0"}
    assert AuditChainLogger(file_path=chain).verify_chain() == []


def test_events_without_a_dialogue_use_the_hook_actor() -> None:
    """A hook has no conversation; inventing a UUID would be a lie in the audit trail."""
    assert audit_chain.conversation_id_from({}) == audit_chain.HOOK_ACTOR
    assert audit_chain.conversation_id_from({"conversation_id": " conv-9 "}) == "conv-9"
    assert audit_chain.conversation_id_from(None) == audit_chain.HOOK_ACTOR


def test_empty_file_is_genesis_not_corruption() -> None:
    _chain_file().write_text("", encoding="utf-8")

    assert audit_chain.append_event("first") is not None
    assert _records(_chain_file())[0]["previous_hash"] == audit_chain.GENESIS_HASH


def test_corrupt_tail_marks_the_chain_instead_of_resetting_it(capsys) -> None:
    """A forged/truncated record must stay visible forever; genesis would erase the evidence."""
    _chain_file().write_text('{"current_hash": "not-the-right-shape"}\n{"broken\n', encoding="utf-8")

    record = audit_chain.append_event("after_corruption")

    assert record is not None
    assert str(record["previous_hash"]).startswith("CHAIN-CORRUPTED-")
    assert "не парсится" in capsys.readouterr().err


def test_a_crash_truncated_last_line_is_not_a_chain_link() -> None:
    chain = _chain_file()
    first = audit_chain.append_event("first")
    assert first is not None
    with chain.open("a", encoding="utf-8") as handle:
        handle.write('{"timestamp": "2026-11-19T00:00:01Z", "cur')  # crash mid-write

    second = audit_chain.append_event("second")

    assert second is not None
    assert second["previous_hash"] == first["current_hash"], "the partial line is not a link"
    # And the next append starts on a fresh line, so it stays parseable — otherwise the
    # partial record would swallow the good one into one unparseable line.
    last_line = chain.read_text(encoding="utf-8").splitlines()[-1]
    assert json.loads(last_line)["event"] == "second"


class _CountingHandle:
    def __init__(self, handle: Any, sizes: list[int]) -> None:
        self._handle = handle
        self._sizes = sizes

    def __enter__(self) -> _CountingHandle:
        return self

    def __exit__(self, *exc: object) -> None:
        self._handle.close()

    def seek(self, *args: int) -> int:
        return int(self._handle.seek(*args))

    def read(self) -> bytes:
        data = self._handle.read()
        self._sizes.append(len(data))
        return data


class _CountingPath:
    """Path proxy that records how many bytes each ``read()`` actually asked for."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self.read_sizes: list[int] = []

    def stat(self) -> os.stat_result:
        return self._path.stat()

    def open(self, mode: str) -> _CountingHandle:
        return _CountingHandle(self._path.open(mode), self.read_sizes)


def test_appending_reads_only_the_tail_of_a_large_chain() -> None:
    """The 21 MB chain must not be re-read for every shell command (it was, per append)."""
    chain = _chain_file()
    record = {"timestamp": "2026-11-19T00:00:00Z", "conversation_id": "c", "event": "bulk"}
    line = json.dumps({**record, "previous_hash": "genesis", "current_hash": "h" * 64})
    chain.write_text("".join(f"{line}\n" for _ in range(2000)), encoding="utf-8")
    assert chain.stat().st_size > 100_000

    counter = _CountingPath(chain)
    previous = audit_chain._previous_hash(counter)

    assert previous == "h" * 64
    assert max(counter.read_sizes) <= 8192, "a full-file read here would defeat the whole point"


def test_a_last_line_longer_than_the_tail_block_is_still_found() -> None:
    """A long command is a long record; the block must grow instead of declaring corruption."""
    long_command = "git commit -m " + "x" * 40_000
    record = audit_chain.append_event("shell_command_gated", {"command": long_command})
    assert record is not None

    chain = _chain_file()
    assert audit_chain._previous_hash(chain) == record["current_hash"]
    assert AuditChainLogger(file_path=chain).verify_chain() == []


def test_the_hook_lock_and_the_product_lock_are_one_lock(tmp_path: Path) -> None:
    """Both writers derive ``.<stem>.lock`` and exclude each other (040).

    Two lock *names* would be as bad as no lock: the chain would still fork under
    concurrency, and the daily verifier would report tampering that never happened.
    """
    chain = tmp_path / "audit-chain.log"
    lock = audit_chain_lock_path(chain)
    assert lock.name == ".audit-chain.lock"

    # Hook holds → product must time out, not enter the critical section.
    with audit_chain._FileLock(lock, timeout=5.0), pytest.raises(AuditWriteDegradedError), product_lock(lock, timeout=0.05):
        pytest.fail("product entered the critical section while the hook held the lock")

    # Product holds → hook must time out.
    with product_lock(lock, timeout=5.0), pytest.raises(TimeoutError), audit_chain._FileLock(lock, timeout=0.05):
        pytest.fail("hook entered the critical section while the product held the lock")


def test_the_lock_dies_with_its_holder_process(tmp_path: Path) -> None:
    """No stale-lock heuristic: the OS releases the lock when the holder is killed.

    The old ``O_EXCL`` lock outlived a killed hook and cost every following command the
    full timeout; worse, the «steal a lock older than 2 s» fix-up could steal a **live**
    holder's lock and fork the chain. ``flock``/``msvcrt`` have neither failure mode.
    """
    lock = audit_chain_lock_path(_chain_file())
    holder = subprocess.Popen(  # noqa: S603 — fixed argv: this interpreter + in-repo hook lib
        [
            sys.executable,
            "-c",
            (
                "import sys, time\n"
                "sys.path.insert(0, sys.argv[1])\n"
                "from pathlib import Path\n"
                "from lib import audit_chain\n"
                "with audit_chain._FileLock(Path(sys.argv[2]), timeout=30.0):\n"
                "    print('held', flush=True)\n"
                "    time.sleep(30)\n"
            ),
            str(_HOOKS_DIR),
            str(lock),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        with contextlib.closing(holder.stdout):
            assert holder.stdout.readline().strip() == "held"
        with pytest.raises(AuditWriteDegradedError), product_lock(lock, timeout=0.05):
            pytest.fail("lock was not exclusive across processes")
    finally:
        holder.kill()
        holder.wait(timeout=10)

    assert audit_chain.append_event("after_holder_died") is not None
    assert AuditChainLogger(file_path=_chain_file()).verify_chain() == []
