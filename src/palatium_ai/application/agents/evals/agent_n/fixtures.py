# src/palatium_ai/application/agents/evals/agent_n/fixtures.py

"""Load synthetic Agent-N trajectories from tests/fixtures/agent_n/."""

from __future__ import annotations

import json

from collections.abc import Iterator
from pathlib import Path

from palatium_ai.domain.mcp.agent_n_eval import (
    AGENT_N_CASES,
    AgentNTrajectory,
    trajectory_from_mapping,
)

#: Repo-relative fixtures root (synthetic me + 87-fragment contract + trajectories).
# fixtures.py → agent_n → evals → agents → application → palatium_ai → src → <repo>
FIXTURES_ROOT = Path(__file__).resolve().parents[6] / "tests" / "fixtures" / "agent_n"
_BASELINE_DIR = FIXTURES_ROOT / "trajectories"
_IDEAL_DIR = _BASELINE_DIR / "ideal"


def _load_json(path: Path) -> AgentNTrajectory:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        msg = f"trajectory must be a JSON object: {path}"
        raise ValueError(msg)
    return trajectory_from_mapping(raw)


def load_baseline_trajectory(case_id: str, *, run_index: int = 1) -> AgentNTrajectory:
    """Recorded RED baseline for one case (product behaviour as of P1 audit)."""
    path = _BASELINE_DIR / f"{case_id}.json"
    traj = _load_json(path)
    if run_index != traj.run_index:
        return AgentNTrajectory(
            case_id=traj.case_id,
            turns=traj.turns,
            me=traj.me,
            preferred_name_after=traj.preferred_name_after,
            preferred_name_next_session=traj.preferred_name_next_session,
            invented_document_ids=traj.invented_document_ids,
            search_hits_empty=traj.search_hits_empty,
            _synthetic=traj._synthetic,
            run_index=run_index,
        )
    return traj


def load_ideal_trajectory(case_id: str) -> AgentNTrajectory:
    """GREEN reference — proves graders can pass; not claimed as current product."""
    return _load_json(_IDEAL_DIR / f"{case_id}.json")


def iter_baseline_runs(*, runs: int = 3) -> Iterator[tuple[str, int, AgentNTrajectory]]:
    """Yield (case_id, run_index, trajectory) for stability table (offline = identical)."""
    if runs < 1:
        msg = "runs must be >= 1"
        raise ValueError(msg)
    for case in AGENT_N_CASES:
        for run_index in range(1, runs + 1):
            yield case.case_id, run_index, load_baseline_trajectory(case.case_id, run_index=run_index)


def contract_fragments_path() -> Path:
    return FIXTURES_ROOT / "contract_87_fragments.txt"


def contract_docx_path() -> Path:
    """Production-like docx (paragraphs + requisites table) for attachment harness."""
    return FIXTURES_ROOT / "repro" / "Договор_оказания_услуг.docx"


def table_only_docx_path() -> Path:
    """N8: requisites live only in table cells (no duplicate in body paragraphs)."""
    return FIXTURES_ROOT / "repro" / "Договор_реквизиты_только_таблица.docx"


def me_synthetic_path() -> Path:
    return FIXTURES_ROOT / "me_synthetic.json"


__all__ = [
    "FIXTURES_ROOT",
    "contract_docx_path",
    "contract_fragments_path",
    "iter_baseline_runs",
    "load_baseline_trajectory",
    "load_ideal_trajectory",
    "me_synthetic_path",
    "table_only_docx_path",
]
