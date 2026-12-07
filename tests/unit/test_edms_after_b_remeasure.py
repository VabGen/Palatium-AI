"""Tests for ``scripts/edms_after_b_remeasure.py`` — the before/after harness for step B.

No LLM runs here. What is checked is exactly what makes a comparison trustworthy:

* the six arms are the six columns of the report, each with its own summary file (two arms
  sharing one path silently overwrite each other — that bug existed and is pinned now);
* the contract gate is a hard precondition: a red contract aborts before any arm runs;
* the metric flattening carries the three stop reasons the report quotes;
* the diff is symmetric ``before/after`` pairs, and the markdown keeps the sign of the delta.
"""

from __future__ import annotations

import json
import os

from pathlib import Path

import pytest

from scripts import edms_after_b_remeasure as harness


def test_six_arms_in_the_documented_order() -> None:
    names = [arm.name for arm in harness.ARMS]
    assert names == ["dev baseline", "dev bounded", "dev bounded-exp", "test baseline", "test bounded", "test bounded-exp"]


def test_every_arm_writes_its_own_summary() -> None:
    """Two arms once shared ``baseline_x5.json``; the second overwrote the first."""
    summaries = [arm.summary for arm in harness.ARMS]
    assert len(set(summaries)) == len(summaries)
    assert all(path.parent.name == "after_b" for path in summaries)


def test_arm_flags_match_the_frozen_run() -> None:
    by_name = {arm.name: arm for arm in harness.ARMS}
    for name, arm in by_name.items():
        command = arm.command
        assert "--runs" in command
        assert command[command.index("--runs") + 1] == str(harness.RUNS_PER_CASE)
        assert ("--bounded" in command) == ("bounded" in name), name
        assert ("--test-only" in command) == name.startswith("test"), name
        assert ("--expand-loop-intents" in command) == name.endswith("exp"), name


def test_summary_key_matches_the_half_of_the_set() -> None:
    for arm in harness.ARMS:
        expected = "dev" if arm.name.startswith("dev") else "test_aggregate_only"
        assert arm.summary_key == expected, arm.name


def test_plan_lists_gate_and_every_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert harness.main(["--plan"]) == 0
    out = capsys.readouterr().out
    assert "tests/contract must be green" in out
    assert "case_set from --before" in out
    for arm in harness.ARMS:
        assert " ".join(arm.command) in out
    assert out.count("run_agent_s_live.py") == len(harness.ARMS)


def test_grader_drift_is_reported(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A grader edit moves ``green`` without touching the product: the diff must say so."""
    grader = tmp_path / "agent_s_eval.py"
    artifact = tmp_path / "baseline_x5.json"
    for path in (grader, artifact):
        path.write_text("x", encoding="utf-8")
    monkeypatch.setattr(harness, "_GRADER", grader)
    monkeypatch.setattr(harness, "_REFERENCE_ARTIFACT", artifact)

    assert harness._grader_drift() is None, "same mtime is not drift"
    later = artifact.stat().st_mtime + 60
    os.utime(grader, (later, later))
    warning = harness._grader_drift()
    assert warning is not None
    assert "грейдер" in warning


def _summary(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "cases": 200,
        "green": 35,
        "green_share": 0.175,
        "missing_tool_chain": 125,
        "missing_cite": 144,
        "total_calls": 210,
        "extra_calls": 90,
        "total_tokens": 3246755,
        "tokens_per_turn": 15837.83,
        "turns": 205,
        "invented_ids": 0,
        "hitl_violations": 0,
        "loop_turns": 165,
        "loop_stop_reasons": {"invalid_step": 85, "hop_budget": 30, "goal_satisfied": 15, "needs_user": 15},
    }
    base.update(overrides)
    return base


def test_metrics_carry_the_three_stop_reasons() -> None:
    metrics = harness._metrics(_summary())
    assert metrics["stopped_goal"] == 15
    assert metrics["stopped_budget"] == 30
    assert metrics["stopped_needs_user"] == 15


def test_metrics_default_missing_fields_to_zero() -> None:
    metrics = harness._metrics({"cases": 10})
    assert metrics["missing_cite"] == 0
    assert metrics["stopped_goal"] == 0


def test_compare_pairs_before_and_after() -> None:
    before = {"arms": {"dev bounded": {"green": 35, "total_calls": 210}}}
    after = {"dev bounded": {"green": 40, "total_calls": 230}}
    comparison = harness._compare(before, after)
    arms = comparison["arms"]
    assert isinstance(arms, dict)
    row = arms["dev bounded"]
    assert row["green"] == {"before": 35, "after": 40}
    assert row["total_calls"] == {"before": 210, "after": 230}


def test_compare_refuses_an_unknown_arm() -> None:
    with pytest.raises(SystemExit):
        harness._compare({"arms": {}}, {"dev bounded": {"green": 1}})


def test_markdown_keeps_the_sign_of_the_delta(capsys: pytest.CaptureFixture[str]) -> None:
    comparison = harness._compare(
        {"arms": {"dev bounded": {"green": 35, "missing_cite": 144}}},
        {"dev bounded": {"green": 30, "missing_cite": 150}},
    )
    markdown = harness._render_markdown(comparison, {"before": "aaa", "after": "bbb"})
    assert "| dev bounded | `green` | 35 | 30 | -5 |" in markdown
    assert "| dev bounded | `missing_cite` | 144 | 150 | +6 |" in markdown
    assert "`aaa`" in markdown


def test_difference_in_differences_cancels_a_shared_shift() -> None:
    """The grader moves both arms by the same amount; the ΔΔ must keep only the flag's effect."""
    rows = {
        "dev baseline": {"green": {"before": 15, "after": 20}},
        "dev bounded": {"green": {"before": 35, "after": 30}},
        "dev bounded-exp": {"green": {"before": 35, "after": 31}},
    }
    did = harness._difference_in_differences(rows)
    assert did["dev bounded - dev baseline"]["green"] == -10
    assert did["dev bounded-exp - dev baseline"]["green"] == -9


def test_markdown_renders_the_isolation_block() -> None:
    comparison = harness._compare(
        {"arms": {"dev baseline": {"green": 15}, "dev bounded": {"green": 35}}},
        {"dev baseline": {"green": 20}, "dev bounded": {"green": 30}},
    )
    markdown = harness._render_markdown(comparison, {"before": "aaa", "after": "bbb"})
    assert "Изолированный эффект B" in markdown
    assert "| dev bounded - dev baseline | `green` | -10 |" in markdown


def test_gate_abort_prevents_every_measurement(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The owner's rule: no measurements while the contract is red — enforced, not advised."""
    called: list[list[str]] = []
    monkeypatch.setattr(harness, "_contract_gate", lambda: (False, "2 failed"))
    monkeypatch.setattr(harness.subprocess, "run", lambda *args, **kwargs: called.append(list(args[0])))
    before = tmp_path / "before.json"
    before.write_text(json.dumps({"arms": {}}), encoding="utf-8")

    assert harness.remeasure(before, tmp_path / "out") == 2
    assert called == [], "a red contract must not reach a single arm"


def test_snapshot_freezes_every_arm(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    monkeypatch.setattr(harness, "_ARTIFACTS", artifacts)
    payloads: dict[str, dict[str, object]] = {}
    for arm in harness.ARMS:
        payload = payloads.setdefault(arm.artifact, {})
        payload[arm.summary_key] = _summary()
    for name, payload in payloads.items():
        (artifacts / name).write_text(json.dumps(payload), encoding="utf-8")

    destination = tmp_path / "metrics.json"
    assert harness.snapshot(destination) == 0
    frozen = json.loads(destination.read_text(encoding="utf-8"))
    assert set(frozen["arms"]) == {arm.name for arm in harness.ARMS}
    assert frozen["schema"] == "agent-s-bounded-metrics/1"
    assert frozen["arms"]["dev bounded"]["green"] == 35


def test_snapshot_refuses_missing_artifacts(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(harness, "_ARTIFACTS", tmp_path)
    assert harness.snapshot(tmp_path / "metrics.json") == 2


def test_case_set_gate_accepts_the_same_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(harness, "_case_ids", lambda: {"dev": ["S1", "S2"], "test": ["S41"]})
    assert harness._check_case_set({"case_set": {"dev": ["S1", "S2"], "test": ["S41"]}}) is None


def test_case_set_gate_names_what_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(harness, "_case_ids", lambda: {"dev": ["S1", "S3"], "test": ["S41"]})
    error = harness._check_case_set({"case_set": {"dev": ["S1", "S2"], "test": ["S41"]}})
    assert error is not None
    assert "S3" in error
    assert "S2" in error


def test_case_set_gate_refuses_a_payload_without_the_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(harness, "_case_ids", lambda: {"dev": [], "test": []})
    assert harness._check_case_set({}) is not None
