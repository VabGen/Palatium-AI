"""I12 — no threshold, test or gate may be weakened to buy a green run.

The invariant cannot be checked by a single assertion, so it is checked structurally: the
places where a gate is usually disabled are scanned, and the ratchet must be wired into every
gate that is supposed to use it. A gate that exists but is not called is decoration.

A documented, dated non-blocking window is *not* a weakening — it is the same discipline the
repository already uses for `pip-audit-ignore.txt` and `trivy-ignore.txt`: the exception carries
an expiry date, and the day it expires this test turns red until the cutover is done.
"""

from __future__ import annotations

import re

from datetime import UTC, datetime

from tests.support.invariants import REPO_ROOT, read_source, relative

_RATCHET_SCRIPT = "check_invariant_ratchet.py"
#: Build the pattern from parts so this file does not match itself (no self-exclusion list).
_SILENCER = re.compile(r"pytest\.mark\.(?:skip|skipif|xfail)\b")
_KNOB = "continue-on-error:"
_ISO_DATE = re.compile(r"(20\d{2}-\d{2}-\d{2})")
#: How far above the knob an expiry date may sit (comment block directly above the line).
_DATE_LOOKBACK = 3


def _expiry_above(lines: list[str], index: int) -> str | None:
    """The cutover date documented immediately above ``index``, if any."""
    for line in reversed(lines[max(0, index - _DATE_LOOKBACK) : index]):
        stripped = line.strip()
        match = _ISO_DATE.search(stripped)
        if match is not None:
            return match.group(1)
        if stripped and not stripped.startswith("#"):
            # A blank/comment block documents the knob; anything else does not belong to it.
            return None
    return None


def test_non_blocking_windows_carry_a_future_expiry() -> None:
    today = datetime.now(UTC).date()
    offenders: list[str] = []
    for path in sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml")):
        lines = read_source(path).splitlines()
        for index, line in enumerate(lines):
            stripped = line.strip()
            if not stripped.startswith(_KNOB):
                continue
            if stripped.split(":", 1)[1].split("#", 1)[0].strip().lower() not in {"true", "yes"}:
                continue
            expiry = _expiry_above(lines, index)
            if expiry is None:
                offenders.append(f"{relative(path)}:{index + 1} (no dated cutover)")
                continue
            if datetime.fromisoformat(expiry).date() <= today:
                offenders.append(f"{relative(path)}:{index + 1} (cutover date {expiry} has passed)")
    assert not offenders, (
        f"I12: an undated or expired non-blocking window at {offenders}. Either make the gate "
        "blocking or document a cutover date in the comment above the knob — 'temporarily "
        "ignored' without an expiry is how a gate disappears (082)."
    )


def test_invariant_suite_cannot_be_silenced() -> None:
    """The conftest refuses these markers; this scan survives deleting the conftest."""
    offenders: list[str] = []
    for path in sorted((REPO_ROOT / "tests" / "invariants").glob("*.py")):
        for lineno, line in enumerate(read_source(path).splitlines(), start=1):
            if _SILENCER.search(line):
                offenders.append(f"{relative(path)}:{lineno}")
    assert not offenders, (
        f"I12: invariant tests carry a silencing marker at {offenders}; leave the test red and "
        "out of ratchet.json instead of skipping it"
    )


def test_ratchet_is_wired_into_every_gate() -> None:
    """A ratchet nobody calls cannot fail, and a gate that cannot fail is absent."""
    pre_commit = read_source(REPO_ROOT / ".pre-commit-config.yaml")
    workflow = REPO_ROOT / ".github" / "workflows" / "invariants.yml"
    assert _RATCHET_SCRIPT in pre_commit, f"I12: {_RATCHET_SCRIPT} is not wired into pre-commit"
    assert workflow.is_file(), f"I12: {relative(workflow)} is missing"
    assert _RATCHET_SCRIPT in read_source(workflow), f"I12: {_RATCHET_SCRIPT} is not wired into CI"
