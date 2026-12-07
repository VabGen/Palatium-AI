# src/palatium_ai/application/agents/evals/agent_h/live_runner.py

"""Collect H1–H20 trajectories from the real IntentService hot path.

Externals only: stub EDMS MCP over the synthetic document set, stub attachments,
in-memory profile + synthetic me, real LLM (gateway). Graders stay
``agent_h_eval.collect_h_metrics`` — unchanged by any run.

Part 1 (baseline) and part 2 (pipeline vs bounded loop) use the same runner: the only
difference is the ``ORCHESTRATION_BOUNDED_TOOL_SELECTION`` flag, which is read by the
product at settings-build time, and the ``arm`` label recorded here.
"""

from __future__ import annotations

import json

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from palatium_ai.application.agents.evals.agent_h.live_attachments import AgentHStubAttachmentService, HStubBlock
from palatium_ai.application.agents.evals.agent_h.live_mcp import AgentHStubMcpRegistry, h_stub_docs
from palatium_ai.application.agents.evals.agent_h.suite import H_SUITE_DEV, HSuite, SuiteName, suite_by_name
from palatium_ai.domain.mcp.agent_h_eval import (
    AgentHCase,
    AgentHMetrics,
    AgentHTrajectory,
    collect_h_metrics,
)
from palatium_ai.domain.mcp.agent_n_eval import AgentNSyntheticMe, AgentNTurn
from palatium_ai.domain.memory.namespaces import user_namespace
from palatium_ai.domain.memory.profile_facts import profile_entry_key

if TYPE_CHECKING:
    from collections.abc import Sequence

    from palatium_ai.core.config.settings import Settings
    from palatium_ai.domain.attachments.context import AttachmentTextState

LIVE_TRAJECTORIES_ROOT = H_SUITE_DEV.trajectories_root

#: Which arm produced the rows: the shipped pipeline or the bounded tool loop.
RunArm = Literal["pipeline", "bounded"]


@dataclass(frozen=True, slots=True)
class HLiveRunMeta:
    """Model/config facts recorded in the H report (no secrets)."""

    arm: RunArm
    model_label: str
    gateway_base: str
    default_provider: str
    runs: int
    cases: tuple[str, ...]
    bounded_flag: bool


@dataclass(frozen=True, slots=True)
class HLiveCaseResult:
    case_id: str
    run_index: int
    metrics: AgentHMetrics
    trajectory: AgentHTrajectory
    answer_excerpt: str
    arm: RunArm = "pipeline"
    error: str = ""
    #: Which frozen set produced the row (``dev`` = H1–H20, ``test`` = H21–H40).
    suite: SuiteName = "dev"
    #: P6 step 0: model calls and tokens of the whole run, summed over its turns from
    #: ``agent.turn.hops`` (the product's own per-turn collector), not just the bounded loop.
    token_total: int = 0
    llm_calls: int = 0
    #: Per-turn ``(turn, token_total, llm_calls)`` from the turn trace, for the report.
    tokens_by_turn: tuple[dict[str, int], ...] = ()


def synthetic_me_payload(me: AgentNSyntheticMe) -> dict[str, object]:
    return {
        "_synthetic": True,
        "user_id": me.user_id,
        "org_id": me.org_id,
        "firstName": me.first_name,
        "lastName": me.last_name,
        "middleName": me.middle_name,
        "displayName": me.display_name,
    }


def default_profile_seed(me: AgentNSyntheticMe) -> dict[str, str]:
    """Same seed contract as production (P2a): preferred_name = firstName."""
    seed: dict[str, str] = {
        "user.preferred_name": me.first_name,
        "user.first_name": me.first_name,
        "user.last_name": me.last_name,
    }
    if me.middle_name:
        seed["user.middle_name"] = me.middle_name
    return seed


async def read_preferred_name(memory: Any, *, user_id: str) -> str | None:
    namespace = user_namespace(user_id)
    row = await memory.get(namespace=namespace, key=profile_entry_key("user.preferred_name"))
    if not isinstance(row, dict):
        return None
    text = row.get("value") or row.get("text")
    return str(text).strip() if text else None


def answer_excerpt(text: str, *, limit: int = 280) -> str:
    compact = " ".join((text or "").split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1] + "…"


@dataclass(frozen=True, slots=True)
class _CaseFixtures:
    mcp: AgentHStubMcpRegistry
    attachments: AgentHStubAttachmentService
    attachment_ids: list[Any] | None
    parse_gaps: tuple[str, ...]


async def prepare_case(case: AgentHCase, *, suite: HSuite = H_SUITE_DEV) -> _CaseFixtures:
    """Parse the case documents once (production parser) and wire the stubs."""
    parsed: dict[str, str] = {}
    for key in case.doc_keys:
        try:
            parsed[key] = await suite.load_doc_text(key)
        except Exception:  # noqa: BLE001 — a corrupt fixture is an expected input
            parsed[key] = ""
    stubs = h_stub_docs(parsed, docs=suite.docs)
    blocks: dict[Any, HStubBlock] = {}
    for doc in stubs:
        text_state: AttachmentTextState = "extracted" if doc.text.strip() else "missing"
        blocks[doc.attachment_id] = HStubBlock(
            attachment_id=doc.attachment_id,
            filename=doc.filename,
            text=doc.text,
            text_state=text_state,
            page_count=1,
        )
    attachment_ids = [doc.attachment_id for doc in stubs] if case.attach_docs and stubs else None
    return _CaseFixtures(
        mcp=AgentHStubMcpRegistry(me=synthetic_me_payload(suite.me), docs=stubs),
        attachments=AgentHStubAttachmentService(blocks=blocks),
        attachment_ids=attachment_ids,
        parse_gaps=suite.parse_gaps(case, tuple(parsed.values())),
    )


async def run_one_case(
    *,
    case: AgentHCase,
    run_index: int,
    settings: Settings,
    arm: RunArm,
    build_stack: Any,
    run_turn: Any,
    hop_capture_cls: Any,
    call_ledger_cls: Any,
    llm_factory_cls: Any,
    bounded_flag: bool = False,
    suite: HSuite = H_SUITE_DEV,
) -> HLiveCaseResult:
    """One live graph run → trajectory → H metrics."""
    fixtures = await prepare_case(case, suite=suite)
    ledger = call_ledger_cls()
    factory = llm_factory_cls(settings, ledger=ledger)
    stack = await build_stack(
        settings,
        ledger=ledger,
        user_id=suite.me.user_id,
        org_id=suite.me.org_id,
        profile=default_profile_seed(suite.me),
        mcp_registry=fixtures.mcp,
        attachment_service=fixtures.attachments,
        llm_factory=factory,
    )

    thread_id = f"agent-h-{case.case_id}-r{run_index}-{uuid4().hex[:8]}"
    capture = hop_capture_cls()
    import logging

    root = logging.getLogger()
    root.addHandler(capture)
    turns: list[AgentNTurn] = []
    last_answer = ""
    error = ""
    token_total = 0
    llm_calls_total = 0
    tokens_by_turn: list[dict[str, int]] = []
    try:
        for turn_index, user_text in enumerate(case.turns_user, start=1):
            turns.append(AgentNTurn(role="user", text=user_text))
            fixtures.mcp.reset_calls()
            task_id = f"{case.case_id}-r{run_index}-t{turn_index}"
            try:
                observation = await run_turn(
                    stack.service,
                    text=user_text,
                    thread_id=thread_id,
                    task_id=task_id,
                    user_id=stack.user_id,
                    org_id=stack.org_id,
                    capture=capture,
                    scenario_id=case.case_id,
                    turn_index=turn_index,
                    attachment_ids=fixtures.attachment_ids,
                )
            except Exception as exc:  # noqa: BLE001 — the harness must grade partial failures
                error = f"{type(exc).__name__}: {exc}"
                turns.append(
                    AgentNTurn(
                        role="assistant",
                        text="",
                        tools=fixtures.mcp.tool_names_called(),
                        stop_reason="harness_error",
                    )
                )
                break
            last_answer = observation.answer_text or ""
            if observation.error and not last_answer:
                error = observation.error
            # Token accounting per turn from the product's own hop record (ADR 0033):
            # every arm/turn, not only the bounded loop.
            hops = observation.hops
            turn_tokens = hops.token_total if hops is not None else 0
            turn_llm_calls = hops.llm_calls if hops is not None else 0
            token_total += turn_tokens
            llm_calls_total += turn_llm_calls
            tokens_by_turn.append(
                {"turn": turn_index, "token_total": turn_tokens, "llm_calls": turn_llm_calls},
            )
            turns.append(
                AgentNTurn(
                    role="assistant",
                    text=last_answer,
                    tools=fixtures.mcp.tool_names_called(),
                    stop_reason=observation.status or "",
                )
            )
    finally:
        root.removeHandler(capture)

    preferred_after = await read_preferred_name(stack.memory, user_id=suite.me.user_id)
    trajectory = AgentHTrajectory(
        case_id=case.case_id,
        turns=tuple(turns),
        me=suite.me,
        attachment_chars=fixtures.attachments.delivered_chars,
        parse_gaps=fixtures.parse_gaps,
        preferred_name_after=preferred_after,
        harness_error=error,
        run_index=run_index,
    )
    metrics = collect_h_metrics(case, trajectory)
    return HLiveCaseResult(
        case_id=case.case_id,
        run_index=run_index,
        metrics=metrics,
        trajectory=trajectory,
        answer_excerpt=answer_excerpt(last_answer),
        arm=arm,
        error=error,
        suite=suite.name,
        token_total=token_total,
        llm_calls=llm_calls_total,
        tokens_by_turn=tuple(tokens_by_turn),
    )


def select_cases(case_ids: Sequence[str] | None, *, suite: HSuite = H_SUITE_DEV) -> tuple[AgentHCase, ...]:
    return suite.select(case_ids)


def write_live_trajectory(result: HLiveCaseResult, *, root: Path | None = None) -> Path:
    target = root if root is not None else suite_by_name(result.suite).trajectories_root
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{result.case_id}_r{result.run_index}_{result.arm}.json"
    traj = result.trajectory
    payload = {
        "_synthetic": True,
        "source": "agent_h_live",
        "suite": result.suite,
        "arm": result.arm,
        "case_id": traj.case_id,
        "run_index": traj.run_index,
        "attachment_chars": traj.attachment_chars,
        "parse_gaps": list(traj.parse_gaps),
        "preferred_name_after": traj.preferred_name_after,
        "turns": [
            {"role": turn.role, "text": turn.text, "tools": list(turn.tools), "stop_reason": turn.stop_reason}
            for turn in traj.turns
        ],
        "answer_excerpt": result.answer_excerpt,
        "success": result.metrics.success,
        "red_class": result.metrics.red_class,
        "reasons": list(result.metrics.reasons),
        "harness_error": result.error or None,
        # P6 step 0: every arm/turn is accounted for (SQL: this is the sum over turns).
        "token_total": result.token_total,
        "llm_calls": result.llm_calls,
        "tokens_by_turn": list(result.tokens_by_turn),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _stored_tokens(raw: Mapping[str, object]) -> tuple[int, int, tuple[dict[str, int], ...]]:
    def _int_value(value: object) -> int:
        if isinstance(value, bool):
            return 0
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.isdigit():
            return int(value)
        return 0

    by_turn_raw = raw.get("tokens_by_turn")
    by_turn: list[dict[str, int]] = []
    if isinstance(by_turn_raw, list):
        for item in by_turn_raw:
            if not isinstance(item, Mapping):
                continue
            by_turn.append(
                {
                    "turn": _int_value(item.get("turn")),
                    "token_total": _int_value(item.get("token_total")),
                    "llm_calls": _int_value(item.get("llm_calls")),
                }
            )
    return _int_value(raw.get("token_total")), _int_value(raw.get("llm_calls")), tuple(by_turn)


def load_results_from_disk(
    *,
    root: Path | None = None,
    arm: RunArm | None = None,
    suite: HSuite = H_SUITE_DEV,
) -> list[HLiveCaseResult]:
    """Re-grade persisted H trajectories (no LLM) for report rebuild."""
    target = root if root is not None else suite.trajectories_root
    if not target.is_dir():
        return []
    results: list[HLiveCaseResult] = []
    for path in sorted(target.glob("H*_r*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            continue
        stored_arm = str(raw.get("arm") or "pipeline")
        if arm is not None and stored_arm != arm:
            continue
        from palatium_ai.domain.mcp.agent_h_eval import trajectory_from_mapping

        traj = trajectory_from_mapping(raw)
        try:
            case = suite.case(traj.case_id)
        except KeyError:
            continue
        metrics = collect_h_metrics(case, traj)
        token_total, llm_calls, tokens_by_turn = _stored_tokens(raw)
        stored_suite = raw.get("suite")
        result_suite: SuiteName = "test" if stored_suite == "test" else suite.name
        results.append(
            HLiveCaseResult(
                case_id=traj.case_id,
                run_index=traj.run_index,
                metrics=metrics,
                trajectory=traj,
                answer_excerpt=str(raw.get("answer_excerpt") or ""),
                arm=stored_arm,  # type: ignore[arg-type]
                error=str(raw.get("harness_error") or ""),
                suite=result_suite,
                token_total=token_total,
                llm_calls=llm_calls,
                tokens_by_turn=tokens_by_turn,
            )
        )
    return results


__all__ = [
    "LIVE_TRAJECTORIES_ROOT",
    "HLiveCaseResult",
    "HLiveRunMeta",
    "RunArm",
    "answer_excerpt",
    "default_profile_seed",
    "load_results_from_disk",
    "prepare_case",
    "read_preferred_name",
    "run_one_case",
    "select_cases",
    "synthetic_me_payload",
    "write_live_trajectory",
]
