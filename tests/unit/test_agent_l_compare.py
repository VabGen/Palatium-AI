"""The L comparison must resample *cases*, not only runs (owner step 0).

Run-only bootstrap understates uncertainty because it cannot show a different mix of
dialogs. These tests pin the mechanics: the cluster mean is computed over resampled
cases, a delta with identical artifacts is exactly zero, and duplicate ids across case
files fail loudly instead of silently merging two sets.
"""

from __future__ import annotations

#: Seedable ``random.Random`` is the point here: a bootstrap must be reproducible, not
#: cryptographic. The production script carries the same justification.
# ruff: noqa: S311
import random
import sys

from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from agent_l_compare import (  # noqa: E402
    ACCEPTANCE_SPLITS,
    CaseScore,
    _bootstrap_cluster_delta,
    _cluster_mean,
    _split_mean,
    load_all_cases,
)


def _case(case_id: str, runs: tuple[bool, ...], split: str = "dev") -> CaseScore:
    return CaseScore(case_id=case_id, split=split, dialog="d", runs=runs)


def test_split_mean_is_mean_over_cases_not_runs() -> None:
    scores = [_case("a", (True, True, True, True, True)), _case("b", (False, False, False, False, False))]
    # 5 passing runs of one case must not outweigh one failing case.
    assert _split_mean(scores) == pytest.approx(0.5)


def test_cluster_mean_resamples_cases_with_replacement() -> None:
    scores = [_case("a", (True,) * 5), _case("b", (False,) * 5)]
    means = {_cluster_mean(scores, random.Random(seed)) for seed in range(40)}
    # A resample of two clusters can be {a,a} = 1.0, {b,b} = 0.0, or a mix.
    assert means == {0.0, 0.5, 1.0}


def test_delta_of_identical_artifacts_has_no_systematic_bias() -> None:
    """Same scores on both sides: the interval must straddle zero, not invent a gain."""
    scores = [_case("a", (True,) * 5), _case("b", (False,) * 5), _case("c", (True, False, True, False, True))]
    low, high = _bootstrap_cluster_delta(scores, scores, iterations=500, rng=random.Random(1))
    assert low < 0.0 < high
    assert abs(low) < 0.5
    assert abs(high) < 0.5


def test_delta_ci_is_finite_and_ordered() -> None:
    current = [_case("a", (True,) * 5), _case("b", (True,) * 5), _case("c", (True, True, True, True, False))]
    baseline = [_case("a", (False,) * 5), _case("b", (True,) * 5), _case("c", (False,) * 5)]
    low, high = _bootstrap_cluster_delta(current, baseline, iterations=500, rng=random.Random(2))
    assert low <= high
    assert low >= 0.0  # every case either gains or stays level; the worst resample is zero
    assert high <= 1.0


def test_acceptance_splits_are_dev_and_test2() -> None:
    assert ACCEPTANCE_SPLITS == ("dev", "test2")


def test_load_all_cases_rejects_duplicate_ids(tmp_path: Path) -> None:
    first = tmp_path / "a.jsonl"
    second = tmp_path / "b.jsonl"
    line = '{"id": "L1", "split": "dev", "dialog": "d", "state": "no_file", "sed": "valid", "turn": 1, "checks": ["no_jargon"]}\n'
    first.write_text(line, encoding="utf-8")
    second.write_text(line, encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate case id L1"):
        load_all_cases((first, second))
