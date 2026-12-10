"""Declared L exclusions are a *pair* operation and must be explained (owner, 2026-12-08).

L10 was a known false positive of the v1 phrase list. Its exclusion is now **retired**,
not deleted: grader v2 replaced the phrase list with a structural check, so the case is
scored again on both sides while the diagnosis and the retirement reason stay readable.
Dropping a case from one side only would bias the delta, and an exclusion without a
reason would be a silent gate change (I12).
"""

from __future__ import annotations

import json
import sys

from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPTS = _REPO_ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from agent_l_compare import (  # noqa: E402
    DEFAULT_EXCLUSIONS,
    CaseScore,
    _read_baseline,
    _write_baseline,
    read_exclusions,
    read_retired_exclusions,
)

BASELINE_V2 = _REPO_ROOT / "tests" / "fixtures" / "agent_l" / "baseline_v2.json"


def test_no_active_exclusion_after_grader_v2() -> None:
    """L10's exclusion is retired with the v2 grader: the false positive cannot recur."""
    excluded = read_exclusions(_REPO_ROOT / DEFAULT_EXCLUSIONS)
    assert excluded == {}


def test_retired_l10_keeps_its_record_and_reason() -> None:
    retired = read_retired_exclusions(_REPO_ROOT / DEFAULT_EXCLUSIONS)
    assert set(retired) == {"L10"}
    assert "structural" in retired["L10"].casefold()
    # Retired ≠ deleted: the original diagnosis is still readable next to the reason.
    payload = json.loads((_REPO_ROOT / DEFAULT_EXCLUSIONS).read_text(encoding="utf-8"))
    assert "synonym" in payload["retired"][0]["reason"].casefold()
    assert payload["retired"][0]["retired_on"] == "2026-12-08"


def test_exclusion_without_reason_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "exclusions.json"
    path.write_text(
        json.dumps({"entries": [{"case_id": "L10", "reason": "  "}]}, ensure_ascii=False),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="needs case_id and reason"):
        read_exclusions(path)


def test_duplicate_exclusion_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "exclusions.json"
    entry = {"case_id": "L10", "reason": "known false positive"}
    path.write_text(json.dumps({"entries": [entry, entry]}, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate case id L10"):
        read_exclusions(path)


def test_missing_exclusion_file_means_no_exclusions(tmp_path: Path) -> None:
    assert read_exclusions(tmp_path / "nope.json") == {}


def test_recorded_baseline_drops_the_excluded_case_and_keeps_failing_map(tmp_path: Path) -> None:
    path = tmp_path / "baseline.json"
    scores = [
        CaseScore(case_id="L1", split="dev", dialog="d", runs=(True, True), failing=()),
        CaseScore(case_id="L2", split="dev", dialog="d", runs=(False, True), failing=("no_jargon",)),
    ]
    _write_baseline(path, scores, (Path("cases.jsonl"),), {"L99": "owner exclusion"})
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["excluded"] == {"L99": "owner exclusion"}
    assert payload["failing"] == {"L1": [], "L2": ["no_jargon"]}

    runs, failing = _read_baseline(path)
    assert runs == {"L1": [True, True], "L2": [False, True]}
    assert failing == {"L1": (), "L2": ("no_jargon",)}


def test_baseline_without_failing_map_is_unknown_not_zero(tmp_path: Path) -> None:
    """A v1 baseline has no per-case failing checks; the safety comparison must say so."""
    path = tmp_path / "baseline_v1.json"
    path.write_text(json.dumps({"cases": {"L1": [True]}}), encoding="utf-8")
    runs, failing = _read_baseline(path)
    assert runs == {"L1": [True]}
    assert failing is None


def test_shipped_baseline_v2_scores_l10_again() -> None:
    """After the v2 cutover the baseline includes L10, graded structurally (pass=5/5)."""
    payload = json.loads(BASELINE_V2.read_text(encoding="utf-8"))
    assert payload["grader"] == "v2"
    assert payload["excluded"] == {}
    assert payload["cases"]["L10"] == [True, True, True, True, True]
    # 40 L-dev cases, none dropped.
    dev_cases = [case_id for case_id in payload["cases"] if int(case_id[1:]) <= 40]
    assert len(dev_cases) == 40


def test_retired_entries_are_not_applied_as_exclusions(tmp_path: Path) -> None:
    path = tmp_path / "exclusions.json"
    path.write_text(
        json.dumps(
            {
                "entries": [],
                "retired": [{"case_id": "L10", "retired_reason": "fixed by grader v2"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    assert read_exclusions(path) == {}
    assert read_retired_exclusions(path) == {"L10": "fixed by grader v2"}
