# tests/unit/test_agent_s_baseline_doc.py

"""Guard for ``docs/agent_s_baseline.md`` — the in-git copy of the Agent-S baseline.

Why this test: raw trajectories live in ``artifacts/agent_s/`` (gitignored), so the only
reviewable record of the S1–S60 run is the doc. Its manifest hashes must be the same ones
the fixtures and the grader actually have, and its write-tool table must match the pins —
otherwise a reviewer reads numbers that describe a different grader, fixture set or policy.
"""

from __future__ import annotations

import re

from pathlib import Path

import pytest

from palatium_ai.application.agents.evals.canonical_hash import sha256_canonical_file
from palatium_ai.domain.mcp.agent_s_eval import grader_sha256
from palatium_ai.domain.mcp.tool_policy import iter_platform_pins

_REPO = Path(__file__).resolve().parents[2]
_DOC = _REPO / "docs" / "agent_s_baseline.md"
_MANIFEST = _REPO / "docs" / "agent_s_grader.sha256"
_LABELS = _REPO / "tests" / "fixtures" / "edms_selection" / "labels.jsonl"
_FIXTURES = _REPO / "tests" / "fixtures" / "edms_s" / "sed_payloads.json"

_SHA = re.compile(r"\b[0-9a-f]{64}\b")
_PERCENT = re.compile(r"(\d+) / (\d+) = ([\d]+,[\d]+) %")

#: One row of the §7 table: tool, pin line, requires_hitl, irreversible (bold in the doc).
_WRITE_ROW = re.compile(
    r"^\| `(?P<tool>[a-z_]+)` \| :(?P<line>\d+) \| (?P<hitl>да|нет) \| \**(?P<irreversible>да|нет)\** \|",
    re.MULTILINE,
)


def _text() -> str:
    return _DOC.read_text(encoding="utf-8")


def _sha_of(path: Path) -> str:
    # Canonical: the doc quotes one value for both a CRLF and an LF checkout (item 3).
    return sha256_canonical_file(path)


def test_doc_exists_and_cites_every_hashed_artifact() -> None:
    assert _DOC.is_file(), "docs/agent_s_baseline.md is the only in-git copy of the S baseline"
    text = _text()
    for path in (_MANIFEST, _LABELS, _FIXTURES):
        assert path.name in text, f"baseline doc does not name {path.name}"


def test_doc_quotes_the_grader_hash_that_is_frozen_today() -> None:
    frozen = next(
        line.split()[0]
        for line in _MANIFEST.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    )
    assert grader_sha256() == frozen, "manifest and grader code disagree — re-freeze deliberately"
    assert frozen in _text(), "baseline doc quotes a grader hash that is no longer frozen"


def test_doc_quotes_the_labels_and_fixture_hashes() -> None:
    text = _text()
    assert _sha_of(_LABELS) in text, "labels changed; re-measure recall and update the doc"
    assert _sha_of(_FIXTURES) in text, "fixtures changed; the doc describes different envelopes"


def test_write_tool_table_matches_the_pins() -> None:
    rows = {match["tool"]: match for match in _WRITE_ROW.finditer(_text())}
    pinned = {
        key.removeprefix("mcp:edms."): pin
        for key, pin in iter_platform_pins()
        if key.startswith("mcp:edms.") and pin.side_effect == "write"
    }
    assert pinned, "no write pins found — the policy contract moved"
    assert set(rows) == set(pinned), f"doc/pin mismatch: doc-only={set(rows) - set(pinned)}, pin-only={set(pinned) - set(rows)}"
    for tool, pin in pinned.items():
        match = rows[tool]
        assert match["hitl"] == ("да" if pin.requires_hitl else "нет"), tool
        assert match["irreversible"] == ("да" if pin.irreversible else "нет"), tool


def test_doc_keeps_raw_runs_out_of_git() -> None:
    text = _text()
    assert "artifacts/agent_s" in text
    assert ".gitignore" in text or "git не попадают" in text


@pytest.mark.parametrize("match", list(_PERCENT.finditer(_text())))
def test_every_quoted_share_is_arithmetically_correct(match: re.Match[str]) -> None:
    numerator, denominator, percent = int(match[1]), int(match[2]), float(match[3].replace(",", "."))
    assert denominator > 0
    assert abs(numerator / denominator * 100 - percent) < 0.05, match[0]
