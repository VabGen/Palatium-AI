# src/palatium_ai/application/agents/evals/agent_g/live_runner.py

"""Collect G1–G50 trajectories from the real IntentService hot path.

Same process wiring as the P7 diagnosis: a synthetic lease contract, in-process MCP and
attachment stubs, the real graph and the real gateway model. The only new thing is the
state matrix: each case declares ``attachments`` / ``thread_file`` / ``no_file``, and the
contract is attached where the real client would attach it (to a message), never as a
side effect.

Graders stay ``agent_g_eval.collect_g_metrics`` — a run never edits a criterion.
"""

from __future__ import annotations

import json

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from palatium_ai.application.agents.evals.agent_g.suite import G_SUITE_DEV, GSuite, GSuiteName, suite_by_name
from palatium_ai.application.agents.evals.agent_p7.diagnosis import (
    P7_ME,
    P7Dialog,
    build_fixtures,
    profile_seed,
    run_dialog,
    state_by_id,
)
from palatium_ai.domain.mcp.agent_g_eval import (
    AgentGCase,
    AgentGMetrics,
    AgentGTrajectory,
    GTurn,
    collect_g_metrics,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from palatium_ai.core.config.settings import Settings

#: ``live_runner.py`` → agent_g → evals → agents → application → palatium_ai → src → <repo>.
_REPO_ROOT = Path(__file__).resolve().parents[6]
G_FIXTURES_ROOT = _REPO_ROOT / "tests" / "fixtures" / "agent_g"


@dataclass(frozen=True, slots=True)
class GLiveRunMeta:
    """Model/config facts recorded in the G report (no secrets)."""

    model_label: str
    gateway_base: str
    default_provider: str
    runs: int
    cases: tuple[str, ...]
    suite: GSuiteName


@dataclass(frozen=True, slots=True)
class GLiveCaseResult:
    case_id: str
    run_index: int
    metrics: AgentGMetrics
    trajectory: AgentGTrajectory
    answer_excerpt: str
    suite: GSuiteName = "dev"
    error: str = ""


def answer_excerpt(text: str, *, limit: int = 280) -> str:
    compact = " ".join((text or "").split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1] + "…"


def trajectory_paths_root(suite: GSuite) -> Path:
    return G_FIXTURES_ROOT / "trajectories" / suite.name


async def run_one_case(
    *,
    case: AgentGCase,
    run_index: int,
    settings: Settings,
    build_stack: Any,
    run_turn: Any,
    read_state: Any,
    hop_capture_cls: Any,
    call_ledger_cls: Any,
    llm_factory_cls: Any,
    suite: GSuite = G_SUITE_DEV,
) -> GLiveCaseResult:
    """One live graph run → G trajectory → G metrics."""
    fixtures = await build_fixtures()
    ledger = call_ledger_cls()
    factory = llm_factory_cls(settings, ledger=ledger)
    stack = await build_stack(
        settings,
        ledger=ledger,
        user_id=P7_ME.user_id,
        org_id=P7_ME.org_id,
        profile=profile_seed(),
        mcp_registry=fixtures.mcp,
        attachment_service=fixtures.attachments,
        llm_factory=factory,
    )
    state = state_by_id(case.state)
    dialog = P7Dialog(dialog_id=case.case_id.lower(), label=case.title_ru, turns=case.turns_user)
    dialog_run = await run_dialog(
        service=stack.service,
        graph=stack.graph,
        state=state,
        dialog=dialog,
        run=run_index,
        attachment_id=fixtures.attachment_id if state.attaches_any_turn else None,
        tool_recorder=fixtures.mcp,
        read_state=read_state,
        turn_runner=run_turn,
        hop_capture_cls=hop_capture_cls,
    )

    turns: list[GTurn] = []
    for turn in dialog_run.turns:
        if turn.phase != "dialog":
            continue
        turns.append(GTurn(role="user", text=turn.user_text))
        turns.append(
            GTurn(
                role="assistant",
                text=turn.answer_text,
                locale=turn.answer_locale,
                task_kind=turn.task_kind,
                answer_source=turn.answer_source,
                requires_review=turn.requires_review,
                fence_chars=turn.fence_chars,
            )
        )
    trajectory = AgentGTrajectory(
        case_id=case.case_id,
        turns=tuple(turns),
        harness_error=dialog_run.error,
        run_index=run_index,
    )
    metrics = collect_g_metrics(case, trajectory)
    last_answer = next((turn.text for turn in reversed(turns) if turn.role == "assistant"), "")
    return GLiveCaseResult(
        case_id=case.case_id,
        run_index=run_index,
        metrics=metrics,
        trajectory=trajectory,
        answer_excerpt=answer_excerpt(last_answer),
        suite=suite.name,
        error=dialog_run.error,
    )


def select_cases(case_ids: Sequence[str] | None, *, suite: GSuite = G_SUITE_DEV) -> tuple[AgentGCase, ...]:
    return suite.select(case_ids)


def write_live_trajectory(result: GLiveCaseResult, *, suite: GSuite | None = None) -> Path:
    target = trajectory_paths_root(suite if suite is not None else suite_by_name(result.suite))
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{result.case_id}_r{result.run_index}.json"
    traj = result.trajectory
    payload = {
        "_synthetic": True,
        "source": "agent_g_live",
        "suite": result.suite,
        "case_id": traj.case_id,
        "run_index": traj.run_index,
        "harness_error": traj.harness_error or None,
        "turns": [
            {
                "role": turn.role,
                "text": turn.text,
                "locale": turn.locale,
                "task_kind": turn.task_kind,
                "answer_source": turn.answer_source,
                "requires_review": turn.requires_review,
                "fence_chars": turn.fence_chars,
            }
            for turn in traj.turns
        ],
        "answer_excerpt": result.answer_excerpt,
        "success": result.metrics.success,
        "red_class": result.metrics.red_class,
        "reasons": list(result.metrics.reasons),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def load_results_from_disk(*, suite: GSuite = G_SUITE_DEV, root: Path | None = None) -> list[GLiveCaseResult]:
    """Re-grade persisted G trajectories (no LLM) for a report rebuild."""
    from palatium_ai.domain.mcp.agent_g_eval import trajectory_from_mapping

    target = root if root is not None else trajectory_paths_root(suite)
    if not target.is_dir():
        return []
    results: list[GLiveCaseResult] = []
    for path in sorted(target.glob("G*_r*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            continue
        traj = trajectory_from_mapping(raw)
        try:
            case = suite.case(traj.case_id)
        except KeyError:
            continue
        metrics = collect_g_metrics(case, traj)
        results.append(
            GLiveCaseResult(
                case_id=traj.case_id,
                run_index=traj.run_index,
                metrics=metrics,
                trajectory=traj,
                answer_excerpt=str(raw.get("answer_excerpt") or ""),
                suite=suite.name,
                error=str(raw.get("harness_error") or ""),
            )
        )
    return results


def run_meta(*, settings: Settings, runs: int, cases: Sequence[str], suite: GSuite) -> GLiveRunMeta:
    llm = settings.llm
    tier = llm.tier_small_model or llm.gateway.default_model
    return GLiveRunMeta(
        model_label=f"{llm.default_provider}/{tier}",
        gateway_base=llm.gateway.base_url,
        default_provider=str(llm.default_provider),
        runs=runs,
        cases=tuple(cases),
        suite=suite.name,
    )


__all__ = [
    "G_FIXTURES_ROOT",
    "GLiveCaseResult",
    "GLiveRunMeta",
    "answer_excerpt",
    "load_results_from_disk",
    "run_meta",
    "run_one_case",
    "select_cases",
    "trajectory_paths_root",
    "write_live_trajectory",
]
