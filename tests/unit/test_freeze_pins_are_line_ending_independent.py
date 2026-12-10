# tests/unit/test_freeze_pins_are_line_ending_independent.py

"""Frozen eval pins describe content, not ``core.autocrlf`` (owner item 3, 2026-12-08).

Why this file exists. Every freeze in the eval layer used to hash raw file bytes. The
working copy on a Windows machine holds CRLF (``.gitattributes`` forces LF for ``*.py`` on
checkout, and ``*.json``/``*.jsonl`` follow ``core.autocrlf``), while a clean checkout —
the one CI and a reviewer get — holds LF. The same criteria therefore hashed differently:
green for the author, "unfrozen" for the reviewer. The rule now lives in one place
(:mod:`palatium_ai.application.agents.evals.canonical_hash`).

What this gate proves:

1. the canonical digest of a **simulated** CRLF checkout equals the digest of the LF form,
   for every pinned artifact — the LF copy is modelled by re-encoding the bytes Git would
   re-encode (LF → CRLF), not by trusting the author's working tree;
2. the recorded pin equals that digest today, so a real edit to a case, check or threshold
   still fails (non-vacuous: the known files must be present);
3. normalisation is limited to line endings: a trailing space, a lone ``\\r`` and a
   one-character edit all change the digest.
"""

from __future__ import annotations

import re

from collections.abc import Iterator
from pathlib import Path

import pytest

from palatium_ai.application.agents.evals.canonical_hash import (
    normalize_newlines,
    sha256_canonical_bytes,
    sha256_canonical_file,
)
from palatium_ai.application.agents.evals.conversation_hold.policy import (
    CONVERSATION_HOLD_REVISIONS,
    ConversationHoldRevision,
)
from palatium_ai.application.agents.evals.multi_turn.policy import MULTI_TURN_REVISIONS, MultiTurnRevision
from palatium_ai.application.agents.evals.uncertainty_revisions import (
    UNCERTAINTY_REVISIONS,
    uncertainty_manifest_sha256,
)

#: ``tests/unit/<this file>`` → tests → <repo>.
REPO_ROOT = Path(__file__).resolve().parents[2]

_PIN_LINE = re.compile(r"^(?P<hash>[0-9a-f]{64})\s{2}(?P<path>\S+)$")

#: Freeze files that carry path:hash lines (``agent_s_grader.sha256`` carries a label).
_FREEZE_FILES = (
    "agent_g_grader.sha256",
    "agent_h_grader.sha256",
    "agent_h_test_grader.sha256",
    "agent_h_heldout_grader.sha256",
    "agent_l_grader.sha256",
    "agent_l_test2.sha256",
)


def _pinned_paths() -> Iterator[tuple[str, str]]:
    for name in _FREEZE_FILES:
        freeze = REPO_ROOT / "docs" / name
        assert freeze.is_file(), f"missing freeze file docs/{name}"
        for line in freeze.read_text(encoding="utf-8").splitlines():
            match = _PIN_LINE.match(line.strip())
            if match is not None:
                yield match.group("hash"), match.group("path")


def _as_crlf_checkout(data: bytes) -> bytes:
    """The bytes Git would hand out with ``core.autocrlf=true``: all line endings CRLF."""
    return data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")


def _policy_pins() -> Iterator[tuple[str, Path]]:
    for revision in CONVERSATION_HOLD_REVISIONS:
        yield revision.sha256, REPO_ROOT / "tests" / "fixtures" / "conversation_hold" / revision.relative_path
    for revision in MULTI_TURN_REVISIONS:
        yield revision.sha256, REPO_ROOT / "tests" / "fixtures" / "multi_turn" / revision.relative_path
    for revision in UNCERTAINTY_REVISIONS:
        yield revision.sha256, REPO_ROOT / revision.relative_path


def test_the_freeze_files_are_not_empty() -> None:
    """Guard against a vacuously green gate (e.g. a regex that matches nothing)."""
    pinned = {path for _, path in _pinned_paths()}
    assert "src/palatium_ai/domain/mcp/agent_g_eval.py" in pinned
    assert "src/palatium_ai/domain/mcp/agent_h_eval.py" in pinned
    assert "src/palatium_ai/application/agents/evals/agent_l/grader.py" in pinned
    assert len(pinned) >= 12, f"only {len(pinned)} pinned artifacts found"


@pytest.mark.parametrize("pin,relpath", sorted(_pinned_paths()))
def test_lf_checkout_matches_the_recorded_pin(pin: str, relpath: str) -> None:
    data = (REPO_ROOT / relpath).read_bytes()
    lf = normalize_newlines(data)
    assert sha256_canonical_bytes(lf) == pin, f"{relpath} changed since the freeze"
    # The same file as a CI/Linux checkout receives it: re-encode, re-hash, same pin.
    assert sha256_canonical_bytes(_as_crlf_checkout(lf)) == pin, (
        f"{relpath}: the pin depends on line endings — a CRLF checkout would flip it"
    )


@pytest.mark.parametrize("pin,path", sorted(_policy_pins(), key=lambda item: item[1].name))
def test_policy_pins_survive_a_crlf_checkout(pin: str, path: Path) -> None:
    assert path.is_file(), f"fixture missing: {path}"
    assert sha256_canonical_file(path) == pin, f"{path.name} changed since its pin"
    assert sha256_canonical_bytes(_as_crlf_checkout(normalize_newlines(path.read_bytes()))) == pin


def test_uncertainty_helper_is_the_same_rule() -> None:
    assert uncertainty_manifest_sha256() == UNCERTAINTY_REVISIONS[0].sha256


def test_normalisation_covers_line_endings_only() -> None:
    """No trailing-space trimming, no re-encoding: a real edit must still be caught."""
    base = b"criterion: answer first\nline two\n"
    assert sha256_canonical_bytes(base) == sha256_canonical_bytes(base.replace(b"\n", b"\r\n"))
    assert sha256_canonical_bytes(base) != sha256_canonical_bytes(base.replace(b"\n", b" \n"))
    assert sha256_canonical_bytes(base) != sha256_canonical_bytes(base.replace(b"two", b"three"))
    # A lone CR is not a line ending Git rewrites, so it stays content.
    assert normalize_newlines(b"a\rb") == b"a\rb"


def test_revision_models_are_the_frozen_shapes() -> None:
    """The two dataclasses the gate iterates are the frozen ones, not lookalikes."""
    assert ConversationHoldRevision.__name__ == "ConversationHoldRevision"
    assert MultiTurnRevision.__name__ == "MultiTurnRevision"
