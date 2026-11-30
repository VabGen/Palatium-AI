#!/usr/bin/env python
"""Invariant ratchet for I1..I22 (rules 000 / 075 / 077 / 082).

Why this exists
---------------
``tests/invariants/`` carries one contract-first test file per invariant of the answer
constitution. Most of those contracts are not implemented yet, so the directory is red by
design. A single "all or nothing" gate would therefore be red for months — and a gate that
is red for months gets switched off in the first week, which is worse than no gate (082).

The ratchet is the smallest mechanism that keeps one honest promise: **the set of blocking
invariants may only grow**. ``tests/invariants/ratchet.json`` names the invariants that must
pass today; every other invariant is measured and reported, never silently dropped.

Modes
-----
``--check-file`` (default; stdlib only, no pytest)
    Validate the ratchet file, prove that every invariant I1..I22 has a test module, and
    prove that the current tree does not *remove* an invariant that ``--base`` already had.
    Cheap enough for a Cursor hook and for ``pre-commit``.
``--run``
    ``--check-file`` first, then run each invariant's own test modules. Ratified invariants
    are blocking. Unratified ones are reported as ``RED`` (contract still missing) or
    ``READY`` (green but not blocking yet — ratify it in the same PR that made it green).

Exit code is non-zero only when a *ratified* invariant is red or the ratchet file itself is
weakened (I12). In GitHub Actions the full table is appended to ``$GITHUB_STEP_SUMMARY``.

Usage
-----
    uv run python scripts/check_invariant_ratchet.py --check-file
    uv run python scripts/check_invariant_ratchet.py --run --base origin/dev
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys

from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
#: Repo-relative on purpose: the same strings are used for ``git show <base>:<path>``.
RATCHET_PATH = Path("tests/invariants/ratchet.json")
TESTS_DIR = Path("tests/invariants")

#: Closed list (000-answer-constitution). Order is display order, not priority.
INVARIANT_IDS: tuple[str, ...] = tuple(f"I{n}" for n in range(1, 23))

#: Tests of the ratchet mechanism itself — not an invariant, always blocking.
META_TEST_FILES: tuple[str, ...] = ("test_ratchet_monotonic.py",)

_ZERO_SHA = re.compile(r"^0+$")
_INVARIANT_FILE = re.compile(r"^test_i(\d{1,2})_.*\.py$")


class RatchetError(RuntimeError):
    """The ratchet is weakened, or the suite it points at cannot be trusted."""


@dataclass(frozen=True)
class InvariantRun:
    """Outcome of one invariant's test modules in a single pytest process."""

    invariant: str
    ratified: bool
    returncode: int
    detail: str

    @property
    def status(self) -> str:
        """``PASS``/``FAIL`` for ratified invariants; ``READY``/``RED`` for the rest."""
        if self.ratified:
            return "PASS" if self.returncode == 0 else "FAIL"
        return "READY" if self.returncode == 0 else "RED"


def _order(invariant: str) -> int:
    """Sort ``I10`` after ``I9`` instead of after ``I1`` (string sort would not)."""
    return int(invariant[1:])


def invariant_test_files(invariant: str, *, tests_dir: Path) -> tuple[Path, ...]:
    """Test modules that own ``invariant`` (``test_i7_*.py``).

    The file name is the registration: a test cannot be added to an invariant by tagging
    it, only by putting it in that invariant's module. One owner per file, no drift.
    """
    return tuple(sorted(tests_dir.glob(f"test_i{invariant[1:]}_*.py")))


def load_ratchet(path: Path) -> tuple[str, ...]:
    """Read and validate the ratified set; raise :class:`RatchetError` on any defect."""
    if not path.is_file():
        msg = f"{path} is missing: the ratchet file is the only source of truth for the gate"
        raise RatchetError(msg)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        msg = f"{path} is not valid JSON: {exc}"
        raise RatchetError(msg) from exc
    if not isinstance(payload, dict):
        msg = f"{path} must be a JSON object"
        raise RatchetError(msg)
    if payload.get("version") != 1:
        msg = f"{path}: 'version' must be 1"
        raise RatchetError(msg)
    raw = payload.get("invariants")
    if not isinstance(raw, list) or not raw:
        msg = f"{path}: 'invariants' must be a non-empty list"
        raise RatchetError(msg)
    if not all(isinstance(item, str) for item in raw):
        msg = f"{path}: every invariant id must be a string"
        raise RatchetError(msg)
    unknown = sorted({item for item in raw if item not in INVARIANT_IDS})
    if unknown:
        msg = f"{path}: unknown invariant id(s) {unknown}; the closed list is I1..I22"
        raise RatchetError(msg)
    if len(set(raw)) != len(raw):
        msg = f"{path}: duplicate invariant id(s)"
        raise RatchetError(msg)
    return tuple(sorted(raw, key=_order))


def validate_suite(ratified: tuple[str, ...], *, tests_dir: Path) -> None:
    """Every invariant needs a test; a ratified one without a test is a phantom gate."""
    if not tests_dir.is_dir():
        msg = f"{tests_dir} is missing"
        raise RatchetError(msg)

    missing = [invariant for invariant in INVARIANT_IDS if not invariant_test_files(invariant, tests_dir=tests_dir)]
    if missing:
        msg = (
            f"no test module for {missing} in {tests_dir}: every invariant of the constitution "
            "needs a test (000), so the ratchet can never point at an empty file set"
        )
        raise RatchetError(msg)

    stray = sorted(
        path.name
        for path in tests_dir.glob("test_i*.py")
        if (match := _INVARIANT_FILE.match(path.name)) is None or f"I{int(match.group(1))}" not in INVARIANT_IDS
    )
    if stray:
        msg = f"{tests_dir}: test files that name no invariant: {stray}"
        raise RatchetError(msg)

    phantom = [invariant for invariant in ratified if not invariant_test_files(invariant, tests_dir=tests_dir)]
    if phantom:
        msg = f"ratchet names {phantom} but no test module matches them"
        raise RatchetError(msg)

    missing_meta = [name for name in META_TEST_FILES if not (tests_dir / name).is_file()]
    if missing_meta:
        msg = f"{tests_dir}: missing ratchet meta test(s) {missing_meta}: the mechanism would be untested"
        raise RatchetError(msg)


def ratchet_ids_at(base: str, *, root: Path = ROOT) -> tuple[str, ...] | None:
    """The ratified set as committed at ``base``; ``None`` when the file was not there yet.

    ``None`` (not ``()``) matters: the first commit that introduces the ratchet has nothing
    to be monotonic against, while an emptied ratchet is a real weakening.
    """
    if not base or _ZERO_SHA.match(base):
        # An all-zero SHA is what GitHub sends as ``before`` on a branch's first push.
        return None
    git = shutil.which("git")
    if git is None:
        msg = "git is not on PATH: the ratchet cannot prove monotonicity"
        raise RatchetError(msg)
    completed = subprocess.run(  # noqa: S603  # absolute executable, fixed argv, no shell
        [git, "show", f"{base}:{RATCHET_PATH.as_posix()}"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if completed.returncode != 0:
        stderr = completed.stderr.strip()
        # "no such file at base" and "base has no commits yet" both mean: nothing to compare
        # against. Anything else (bad ref, not a repo) is a real error the caller must see.
        absent = "does not exist in" in stderr or "exists on disk, but not in" in stderr or "unknown revision" in stderr
        if absent:
            return None
        msg = f"git show {base}:{RATCHET_PATH.as_posix()} failed: {stderr[:300]}"
        raise RatchetError(msg)
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError:
        # A malformed file at ``base`` is a pre-existing state this gate did not create.
        return None
    previous = payload.get("invariants") if isinstance(payload, dict) else None
    if not isinstance(previous, list):
        return None
    return tuple(sorted((item for item in previous if isinstance(item, str)), key=_order))


def removed_invariants(current: tuple[str, ...], previous: tuple[str, ...] | None) -> tuple[str, ...]:
    """Invariants that were blocking at ``previous`` and are not any more."""
    if previous is None:
        return ()
    return tuple(invariant for invariant in previous if invariant not in current)


def check_monotonic(current: tuple[str, ...], previous: tuple[str, ...] | None) -> None:
    """Refuse to un-ratify: dropping an invariant is the classic way to buy a green run."""
    removed = removed_invariants(current, previous)
    if removed:
        msg = (
            f"ratchet weakened: {list(removed)} removed — the set of blocking invariants may only "
            "grow; fixing an implementation never includes deleting its gate (I12)"
        )
        raise RatchetError(msg)


def check_file(*, base: str, root: Path = ROOT) -> tuple[str, ...]:
    """Full static check: shape, suite coverage, monotonicity. Returns the ratified set."""
    ratified = load_ratchet(root / RATCHET_PATH)
    validate_suite(ratified, tests_dir=root / TESTS_DIR)
    check_monotonic(ratified, ratchet_ids_at(base, root=root))
    return ratified


def _tail(text: str) -> str:
    """Last non-empty output line, clipped: enough to see why a module went red."""
    for line in reversed(text.splitlines()):
        if line.strip():
            return line.strip()[:197]
    return ""


def _pytest_run(label: str, files: tuple[Path, ...], *, ratified: bool, root: Path) -> InvariantRun:
    """Run ``files`` in their own pytest process: one label, one unambiguous exit code."""
    if not files:
        msg = f"no test files for {label}: pytest would fall back to collecting the whole tree"
        raise RatchetError(msg)
    argv = [
        sys.executable,
        "-m",
        "pytest",
        *(str(path.relative_to(root)) for path in files),
        "-q",
        "--no-header",
        "--tb=line",
        "-p",
        "no:cacheprovider",
    ]
    completed = subprocess.run(  # noqa: S603  # fixed argv, no shell
        argv,
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    detail = _tail(completed.stdout) or _tail(completed.stderr)
    return InvariantRun(invariant=label, ratified=ratified, returncode=completed.returncode, detail=detail)


def run_invariant(invariant: str, *, ratified: bool, root: Path = ROOT) -> InvariantRun:
    """Run one invariant's modules (``test_i7_*.py`` and friends)."""
    return _pytest_run(
        invariant,
        invariant_test_files(invariant, tests_dir=root / TESTS_DIR),
        ratified=ratified,
        root=root,
    )


def run_meta(*, root: Path = ROOT) -> InvariantRun:
    """Run the ratchet's own tests: always blocking — they guard the mechanism itself."""
    return _pytest_run(
        "meta",
        tuple(root / TESTS_DIR / name for name in META_TEST_FILES),
        ratified=True,
        root=root,
    )


def _print_table(runs: list[InvariantRun]) -> None:
    width = max(len(run.invariant) for run in runs)
    for run in runs:
        scope = "ratified" if run.ratified else "pending "
        print(f"{run.invariant:<{width}}  {run.status:<5}  {scope}  {run.detail}")


def _write_step_summary(runs: list[InvariantRun], ratified: tuple[str, ...], *, base: str) -> None:
    """Append the table to the Actions summary; a red row is visible without opening logs."""
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    pending = [run.invariant for run in runs if not run.ratified]
    lines = [
        "## Invariant ratchet (I1..I22)",
        "",
        f"- blocking (ratified): {', '.join(ratified)}",
        f"- measured, not blocking: {', '.join(pending) or '—'}",
        f"- monotonicity base: `{base}`",
        "",
        "| invariant | ratified | status | detail |",
        "|---|---|---|---|",
    ]
    lines.extend(
        f"| {run.invariant} | {'yes' if run.ratified else 'no'} | {run.status} | {run.detail.replace('|', '\\|')} |"
        for run in runs
    )
    with Path(summary_path).open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def main(argv: list[str] | None = None) -> int:
    """Run the static check, and optionally the whole invariant suite."""
    parser = argparse.ArgumentParser(description="Invariant ratchet for I1..I22 (000 / 077).")
    parser.add_argument("--check-file", action="store_true", help="static check only: no pytest (default)")
    parser.add_argument("--run", action="store_true", help="static check, then run every invariant's tests")
    parser.add_argument(
        "--base",
        default="HEAD",
        help="git ref that must not lose a ratified invariant (default: HEAD, i.e. the last commit)",
    )
    args = parser.parse_args(argv)

    try:
        ratified = check_file(base=args.base)
    except RatchetError as exc:
        print(f"invariant-ratchet: {exc}", file=sys.stderr)
        return 1

    print(f"invariant-ratchet: ratified={','.join(ratified)} base={args.base}")
    if not args.run:
        return 0

    runs = [run_invariant(invariant, ratified=invariant in ratified) for invariant in INVARIANT_IDS]
    runs.append(run_meta())
    _print_table(runs)
    _write_step_summary(runs, ratified, base=args.base)

    failed = [run.invariant for run in runs if run.ratified and run.returncode != 0]
    if failed:
        print(f"invariant-ratchet: FAILED ratified invariant(s): {', '.join(failed)}", file=sys.stderr)
        return 1

    ready = [run.invariant for run in runs if not run.ratified and run.returncode == 0]
    if ready:
        print(f"invariant-ratchet: READY to ratify (green, not blocking yet): {', '.join(ready)}")
    print("invariant-ratchet: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
