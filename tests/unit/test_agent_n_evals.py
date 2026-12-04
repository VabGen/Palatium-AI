# tests/unit/test_agent_n_evals.py

"""P1 Agent-N trajectory evals: RED baseline locked; goal-success xfail unless strict."""

from __future__ import annotations

import os

from pathlib import Path

import pytest

from palatium_ai.application.agents.evals.agent_n.fixtures import (
    FIXTURES_ROOT,
    contract_fragments_path,
    load_baseline_trajectory,
    load_ideal_trajectory,
    me_synthetic_path,
)
from palatium_ai.domain.mcp.agent_n_eval import (
    AGENT_N_CASES,
    build_synthetic_contract_fragments,
    case_by_id,
    collect_metrics,
    grade_trajectory,
)
from palatium_ai.domain.mcp.edms_eval_cases import EDMS_EVAL_CASES


def _strict() -> bool:
    return os.environ.get("PALATIUM_AGENT_N_STRICT", "").strip() in {"1", "true", "TRUE", "yes"}


def test_agent_n_does_not_pollute_edms_eval_cases() -> None:
    """N-series must not enter EDMS_EVAL_CASES (playbook SoT stays E1–E52)."""
    ids = {case.case_id for case in EDMS_EVAL_CASES}
    assert not any(case_id.startswith("N") for case_id in ids)
    assert {c.case_id for c in AGENT_N_CASES} == {
        "N1",
        "N2",
        "N3",
        "N4",
        "N5",
        "N6a",
        "N6b",
        "N7",
        "N8",
        "N9",
        "N10",
    }


def test_synthetic_contract_has_87_fragments_and_planted_requisites() -> None:
    fragments = build_synthetic_contract_fragments(count=87)
    assert len(fragments) == 87
    body = "\n".join(fragments).casefold()
    assert "дг-87/26" in body
    assert "ромашка" in body
    assert "вектор" in body
    assert "1 250 000" in body
    assert "форс-мажор" in body or "непреодолимой силы" in body
    assert contract_fragments_path().is_file()
    on_disk = contract_fragments_path().read_text(encoding="utf-8")
    assert on_disk.count("\n\n") + 1 == 87
    assert me_synthetic_path().is_file()
    assert "_synthetic" in me_synthetic_path().read_text(encoding="utf-8")


@pytest.mark.parametrize("case", AGENT_N_CASES, ids=lambda c: c.case_id)
def test_baseline_trajectory_is_red(case: object) -> None:
    """Lock the P1 RED baseline: current fixtures must fail goal criteria."""
    from palatium_ai.domain.mcp.agent_n_eval import AgentNCase

    assert isinstance(case, AgentNCase)
    traj = load_baseline_trajectory(case.case_id)
    graded = grade_trajectory(case, traj)
    assert graded.ok is False, f"baseline unexpectedly GREEN: {graded.reason}"
    metrics = collect_metrics(case, traj)
    assert metrics.success is False
    assert metrics.reasons


@pytest.mark.parametrize("case", AGENT_N_CASES, ids=lambda c: c.case_id)
def test_ideal_trajectory_is_green(case: object) -> None:
    """Graders can pass — ideal fixtures are not claimed as live product output."""
    from palatium_ai.domain.mcp.agent_n_eval import AgentNCase

    assert isinstance(case, AgentNCase)
    traj = load_ideal_trajectory(case.case_id)
    graded = grade_trajectory(case, traj)
    assert graded.ok is True, graded.reason


@pytest.mark.parametrize("case", AGENT_N_CASES, ids=lambda c: c.case_id)
def test_goal_success_xfail_until_product_fix(case: object) -> None:
    """Goal-success gate: xfail in CI; STRICT makes RED visible as FAILED."""
    from palatium_ai.domain.mcp.agent_n_eval import AgentNCase

    assert isinstance(case, AgentNCase)
    traj = load_baseline_trajectory(case.case_id)
    graded = grade_trajectory(case, traj)
    if _strict():
        assert graded.ok is True, f"STRICT RED: {graded.reason}"
        return
    if graded.ok:
        pytest.fail(f"baseline turned GREEN without lifting xfail: {case.case_id}")
    pytest.xfail(
        reason=(
            f"expected RED {case.case_id}: {graded.reason} "
            f"(anchors: {', '.join(case.audit_anchors)}; "
            "set PALATIUM_AGENT_N_STRICT=1 to fail visibly)"
        )
    )


@pytest.mark.parametrize("case_id", tuple(c.case_id for c in AGENT_N_CASES))
@pytest.mark.parametrize("run_index", (1, 2, 3))
def test_offline_runs_are_stable(case_id: str, run_index: int) -> None:
    """Three offline runs share metrics (fixtures are deterministic)."""
    case = case_by_id(case_id)
    a = collect_metrics(case, load_baseline_trajectory(case_id, run_index=1))
    b = collect_metrics(case, load_baseline_trajectory(case_id, run_index=run_index))
    assert a.success == b.success
    assert a.template_refusal == b.template_refusal
    assert a.unnecessary_clarify == b.unnecessary_clarify
    assert a.topic_drift == b.topic_drift
    assert a.reasons == b.reasons
    assert a.tool_calls == b.tool_calls


def test_fixtures_root_exists() -> None:
    assert FIXTURES_ROOT.is_dir()
    assert (FIXTURES_ROOT / "trajectories" / "N1.json").is_file()


def test_eval_set_documents_n_series() -> None:
    path = Path("docs/integration/edms/EVAL_SET.md")
    text = path.read_text(encoding="utf-8")
    for case_id in ("N1", "N2", "N3", "N4", "N5", "N6a", "N6b", "N7", "N8", "N9", "N10"):
        assert case_id in text
    assert "N6" in text  # legacy id retained as «разделён, grader defect»
    assert "expected RED" in text or "RED baseline" in text
