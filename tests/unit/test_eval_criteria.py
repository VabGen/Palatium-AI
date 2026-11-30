# tests/unit/test_eval_criteria.py

"""P1: the criteria file is a contract, not a wish list.

``evals/criteria.yaml`` is only useful if it cannot drift: a new prompt may not appear
without criteria, a gate may not point at a measurement source that was deleted, and an
unmeasured criterion may not be added silently. The last rule is a ratchet — the number of
``tbd`` gates is pinned here, so progress lowers it and a regression has to argue with CI.
"""

from __future__ import annotations

import textwrap

from pathlib import Path

import pytest

from pydantic import ValidationError

from palatium_ai.application.agents.evals.criteria import (
    MIN_CALIBRATION_LABELS,
    CriteriaDocument,
    Criterion,
    Gate,
    load_criteria,
    validate_criteria,
)
from palatium_ai.application.agents.evals.prompt_revisions import (
    AUDIT_PROMPT_REVISIONS,
    PromptRevision,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]

#: Ratchet: unmeasured (``tbd``) criteria today. Lower it when a gate becomes real;
#: raising it needs the reason in the YAML and a reviewer who accepts the hole.
_MAX_UNMEASURED = 11

_BASELINE_REF = "baseline.json"
_BASELINE_BODY = '{"agents": {"formatter": 1.0}, "tasks": {"formatter/minimal": 1.0}}'


def _document(tmp_path: Path, body: str) -> CriteriaDocument:
    path = tmp_path / "criteria.yaml"
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return load_criteria(path)


def _repo(tmp_path: Path, *, files: dict[str, str] | None = None) -> Path:
    """Minimal tree: baseline JSON, one grader, one corpus."""
    layout = {
        _BASELINE_REF: _BASELINE_BODY,
        "grader.py": "# grader\n",
        "corpus.jsonl": '{"id": "a"}\n',
        "tasks.json": "[]\n",
    }
    layout.update(files or {})
    for relative, content in layout.items():
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return tmp_path


def _entry(
    *,
    prompt_id: str = "formatter.system",
    pin: str = "application/agents/formatter/prompts.py",
    dev: str = "tasks.json",
    heldout: str | None = None,
    redteam: str | None = None,
    heldout_gap: str | None = "no held-out yet",
    redteam_gap: str | None = "no red-team yet",
    metrics: str | None = None,
) -> str:
    metric_block = (
        metrics
        if metrics is not None
        else (
            "      - name: task_pass_rate\n"
            "        computation: code\n"
            f"        gate: {{kind: baseline, baseline_ref: {_BASELINE_REF}, baseline_key: formatter}}\n"
            "        evidence: [grader.py, tasks.json]\n"
        )
    )
    heldout_line = "null" if heldout is None else heldout
    redteam_line = "null" if redteam is None else redteam
    gap_heldout = "" if heldout_gap is None else f"    heldout_gap: {heldout_gap!r}\n"
    gap_redteam = "" if redteam_gap is None else f"    redteam_gap: {redteam_gap!r}\n"
    return (
        "version: 2\n"
        "updated_on: 2026-11-25\n"
        "prompts:\n"
        f"  - prompt_id: {prompt_id}\n"
        f"    pin: {pin}\n"
        "    datasets:\n"
        f"      dev: {dev}\n"
        f"      heldout: {heldout_line}\n"
        f"      redteam: {redteam_line}\n"
        f"{gap_heldout}{gap_redteam}"
        "    metrics:\n"
        f"{metric_block}"
    )


def _revisions(*prompt_ids: str) -> tuple[PromptRevision, ...]:
    return tuple(revision for revision in AUDIT_PROMPT_REVISIONS if revision.prompt_id in prompt_ids)


def _validate(tmp_path: Path, body: str, *, prompt_ids: tuple[str, ...] = ("formatter.system",)) -> tuple[str, ...]:
    document = _document(tmp_path, body)
    return validate_criteria(document, repo_root=_repo(tmp_path), revisions=_revisions(*prompt_ids))


# ---------------------------------------------------------------------------
# The shipped file
# ---------------------------------------------------------------------------


def test_shipped_criteria_are_consistent() -> None:
    document = load_criteria()
    problems = validate_criteria(document, repo_root=_REPO_ROOT)
    assert not problems, "\n".join(problems)


def test_every_pinned_prompt_has_criteria_and_nothing_else_does() -> None:
    document = load_criteria()
    shipped = [entry.prompt_id for entry in document.prompts]
    pinned = [revision.prompt_id for revision in AUDIT_PROMPT_REVISIONS]
    assert sorted(shipped) == sorted(pinned)
    assert len(shipped) == len(set(shipped)) == len(pinned)


def test_unmeasured_criteria_only_shrink() -> None:
    document = load_criteria()
    unmeasured = [
        f"{entry.prompt_id}/{metric.name}" for entry in document.prompts for metric in entry.metrics if metric.gate.kind == "tbd"
    ]
    assert len(unmeasured) <= _MAX_UNMEASURED, f"{len(unmeasured)} tbd criteria, ratchet allows {_MAX_UNMEASURED}: " + ", ".join(
        sorted(unmeasured)
    )


def test_no_gate_carries_a_hand_written_threshold() -> None:
    """There is no numeric-threshold field at all — the model forbids extra keys."""
    with pytest.raises(ValidationError):
        Gate.model_validate({"kind": "baseline", "baseline_ref": _BASELINE_REF, "baseline_key": "formatter", "value": 0.8})


# ---------------------------------------------------------------------------
# Coverage rules
# ---------------------------------------------------------------------------


def test_a_pinned_prompt_without_criteria_is_a_problem(tmp_path: Path) -> None:
    body = _entry()
    problems = _validate(tmp_path, body, prompt_ids=("formatter.system", "critic.system"))
    assert any("critic.system: pinned prompt has no criteria" in problem for problem in problems)


def test_criteria_for_an_unpinned_prompt_is_a_problem(tmp_path: Path) -> None:
    body = _entry(prompt_id="ghost.system", pin="ghost/prompts.py")
    problems = _validate(tmp_path, body)
    assert any("ghost.system: not in AUDIT_PROMPT_REVISIONS" in problem for problem in problems)


def test_pin_must_match_the_registry_path(tmp_path: Path) -> None:
    body = _entry(pin="application/agents/critic/prompts.py")
    problems = _validate(tmp_path, body)
    assert any("pin" in problem and "registry" in problem for problem in problems)


def test_duplicate_metric_names_are_rejected(tmp_path: Path) -> None:
    metrics = (
        "      - name: same\n"
        "        computation: code\n"
        f"        gate: {{kind: baseline, baseline_ref: {_BASELINE_REF}, baseline_key: formatter}}\n"
        "        evidence: [grader.py]\n"
        "      - name: same\n"
        "        computation: code\n"
        "        gate: {kind: all}\n"
        "        evidence: [grader.py]\n"
    )
    problems = _validate(tmp_path, _entry(metrics=metrics))
    assert any("duplicate metric name(s): same" in problem for problem in problems)


# ---------------------------------------------------------------------------
# Evidence and gates
# ---------------------------------------------------------------------------


def test_missing_evidence_path_is_a_problem(tmp_path: Path) -> None:
    metrics = (
        "      - name: task_pass_rate\n"
        "        computation: code\n"
        "        gate: {kind: all}\n"
        "        evidence: [grader.py, deleted_test.py]\n"
    )
    problems = _validate(tmp_path, _entry(metrics=metrics))
    assert any("deleted_test.py' does not exist" in problem for problem in problems)


def test_a_criterion_without_evidence_cannot_be_reproduced(tmp_path: Path) -> None:
    metrics = "      - name: task_pass_rate\n        computation: code\n        gate: {kind: all}\n"
    problems = _validate(tmp_path, _entry(metrics=metrics))
    assert any("no evidence path" in problem for problem in problems)


def test_baseline_key_must_exist_in_the_baseline_file(tmp_path: Path) -> None:
    metrics = (
        "      - name: task_pass_rate\n"
        "        computation: code\n"
        f"        gate: {{kind: baseline, baseline_ref: {_BASELINE_REF}, baseline_key: critic}}\n"
        "        evidence: [grader.py]\n"
    )
    problems = _validate(tmp_path, _entry(metrics=metrics))
    assert any("baseline key 'critic' not in" in problem for problem in problems)


def test_missing_baseline_file_is_a_problem(tmp_path: Path) -> None:
    metrics = (
        "      - name: task_pass_rate\n"
        "        computation: code\n"
        "        gate: {kind: baseline, baseline_ref: gone.json, baseline_key: formatter}\n"
        "        evidence: [grader.py]\n"
    )
    problems = _validate(tmp_path, _entry(metrics=metrics))
    assert any("gone.json' does not exist" in problem for problem in problems)


def test_baseline_gate_needs_a_key() -> None:
    with pytest.raises(ValidationError):
        Gate.model_validate({"kind": "baseline", "baseline_ref": _BASELINE_REF})


def test_zero_gate_cannot_carry_a_baseline() -> None:
    with pytest.raises(ValidationError):
        Gate.model_validate({"kind": "zero", "baseline_ref": _BASELINE_REF, "baseline_key": "formatter"})


def test_tbd_gate_needs_a_reason() -> None:
    with pytest.raises(ValidationError):
        Gate.model_validate({"kind": "tbd", "reason": "   "})


def test_a_measured_gate_cannot_hide_a_reason() -> None:
    with pytest.raises(ValidationError):
        Gate.model_validate({"kind": "all", "reason": "because"})


# ---------------------------------------------------------------------------
# Splits and judges
# ---------------------------------------------------------------------------


def test_missing_heldout_needs_a_named_gap(tmp_path: Path) -> None:
    problems = _validate(tmp_path, _entry(heldout_gap=None))
    assert any("held-out split is absent without a named gap" in problem for problem in problems)


def test_missing_redteam_needs_a_named_gap(tmp_path: Path) -> None:
    problems = _validate(tmp_path, _entry(redteam_gap=None))
    assert any("red-team split is absent without a named gap" in problem for problem in problems)


def test_missing_dataset_file_is_a_problem(tmp_path: Path) -> None:
    problems = _validate(tmp_path, _entry(dev="deleted_tasks.json"))
    assert any("dev dataset 'deleted_tasks.json' does not exist" in problem for problem in problems)


def test_dev_split_is_mandatory() -> None:
    with pytest.raises(ValidationError):
        CriteriaDocument.model_validate(
            {
                "version": 2,
                "updated_on": "2026-11-25",
                "prompts": [
                    {
                        "prompt_id": "formatter.system",
                        "pin": "application/agents/formatter/prompts.py",
                        "datasets": {"heldout": None},
                        "metrics": [
                            {
                                "name": "x",
                                "computation": "code",
                                "gate": {"kind": "all"},
                                "evidence": ["grader.py"],
                            },
                        ],
                    },
                ],
            },
        )


def test_a_gated_llm_judge_needs_human_calibration() -> None:
    with pytest.raises(ValidationError):
        Criterion.model_validate(
            {
                "name": "agreement",
                "computation": "llm_judge",
                "gate": {"kind": "all"},
                "evidence": ["judge.py"],
                "calibration_labels": MIN_CALIBRATION_LABELS - 1,
            },
        )


def test_an_unmeasured_llm_judge_may_declare_no_calibration() -> None:
    criterion = Criterion.model_validate(
        {
            "name": "agreement",
            "computation": "llm_judge",
            "gate": {"kind": "tbd", "reason": "no labels yet"},
            "evidence": ["judge.py"],
        },
    )
    assert criterion.calibration_labels is None


def test_a_code_criterion_cannot_claim_calibration() -> None:
    with pytest.raises(ValidationError):
        Criterion.model_validate(
            {
                "name": "x",
                "computation": "code",
                "gate": {"kind": "all"},
                "evidence": ["grader.py"],
                "calibration_labels": MIN_CALIBRATION_LABELS,
            },
        )
