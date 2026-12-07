# src/palatium_ai/application/agents/evals/agent_n/live_runner.py

"""Collect Agent-N trajectories from the real IntentService hot path.

Externals only: stub EDMS MCP, stub attachments, in-memory profile. Graders stay
``agent_n_eval.collect_metrics`` — unchanged.
"""

from __future__ import annotations

import json
import re

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from palatium_ai.application.agents.evals.agent_n.cassette_llm import (
    CassetteMode,
    CassetteStore,
    cassette_path_for,
)
from palatium_ai.application.agents.evals.agent_n.fixtures import (
    FIXTURES_ROOT,
    contract_docx_path,
    contract_fragments_path,
    table_only_docx_path,
)
from palatium_ai.application.agents.evals.agent_n.live_attachments import (
    DEFAULT_DOCX_FILENAME,
    DOCX_MIME,
    AgentNStubAttachmentService,
)
from palatium_ai.application.agents.evals.agent_n.live_mcp import (
    SYNTHETIC_ATTACHMENT_ID,
    AgentNStubMcpRegistry,
)
from palatium_ai.core.logging import get_logger
from palatium_ai.domain.mcp.agent_n_eval import (
    AGENT_N_CASES,
    SYNTHETIC_ME,
    AgentNCase,
    AgentNMetrics,
    AgentNSyntheticMe,
    AgentNTrajectory,
    AgentNTurn,
    case_by_id,
    collect_metrics,
)
from palatium_ai.domain.memory.namespaces import user_namespace
from palatium_ai.domain.memory.profile_facts import profile_entry_key

logger = get_logger(__name__)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from palatium_ai.core.config.settings import Settings

#: Cases that attach a DocxParser-extracted contract (production attachment path).
_ATTACHMENT_CASES = frozenset({"N3", "N4", "N5", "N7", "N8", "N9", "N10"})
#: Requisites only in table cells (no body duplicate) — DocxParser table join path.
_TABLE_ONLY_CASES = frozenset({"N8"})
#: N6b: empty search — honest absent + no invent; N6a uses hit mode for get_document chain.
_EMPTY_SEARCH_CASES = frozenset({"N6b"})
_PARSE_MAX_CHARS = 200_000

_UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")

CASSETTES_ROOT = FIXTURES_ROOT / "cassettes"
LIVE_TRAJECTORIES_ROOT = FIXTURES_ROOT / "trajectories" / "live"

#: Prior assistant ask for N2 («мое» after name clarify) — seeded into dialog, not LLM.
#: Formal «вы» is the SED default (P3b); matches ``profile_slots`` name question.
_N2_PRIOR_ASK = "Как к вам обращаться?"


@dataclass(frozen=True, slots=True)
class LiveRunMeta:
    """Model/config facts recorded in the live baseline report (no secrets)."""

    mode: CassetteMode
    model_label: str
    temperature_note: str
    gateway_base: str
    default_provider: str
    runs: int
    cases: tuple[str, ...]
    #: P5: True for the bounded-loop arm; the env flag itself is never printed.
    bounded_flag: bool = False


@dataclass(frozen=True, slots=True)
class LiveCaseResult:
    case_id: str
    run_index: int
    metrics: AgentNMetrics
    trajectory: AgentNTrajectory
    answer_excerpt: str
    error: str = ""
    #: P6 step 0: model spend of the whole run, summed over its turns from
    #: ``agent.turn.hops`` (the product's per-turn collector), not only the bounded loop.
    token_total: int = 0
    llm_calls: int = 0
    tokens_by_turn: tuple[dict[str, int], ...] = ()


def load_contract_text() -> str:
    """Plain stub body (offline fixtures / compare). Prefer ``load_extracted_contract_text`` for live."""
    path = contract_fragments_path()
    return path.read_text(encoding="utf-8")


async def load_extracted_contract_text(*, table_only: bool = False) -> str:
    """Parse the Agent-N docx with production ``DocxParser`` (same as real read_attachment)."""
    from palatium_ai.infrastructure.parsing.document_parser import DocxParser

    path = table_only_docx_path() if table_only else contract_docx_path()
    if not path.is_file():
        # Fallback: rebuild via stub text so harness still runs before fixture mint.
        return load_contract_text()
    parser = DocxParser(max_chars=_PARSE_MAX_CHARS)
    parsed = await parser.parse(path.read_bytes(), mime_type=DOCX_MIME, filename=path.name)
    return "\n\n".join(page.text for page in parsed.pages if page.text.strip())


def synthetic_me_payload(me: AgentNSyntheticMe = SYNTHETIC_ME) -> dict[str, object]:
    return {
        "_synthetic": True,
        "user_id": me.user_id,
        "org_id": me.org_id,
        "firstName": me.first_name,
        "lastName": me.last_name,
        "middleName": me.middle_name,
        "displayName": me.display_name,
    }


def default_profile_seed(me: AgentNSyntheticMe = SYNTHETIC_ME) -> dict[str, str]:
    """Match production sed_profile_seed (P2a): preferred_name = firstName + name parts."""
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


def invent_ids_from_text(text: str, *, known: frozenset[str]) -> tuple[str, ...]:
    found = [match.group(0) for match in _UUID_RE.finditer(text or "")]
    return tuple(uid for uid in found if uid.casefold() not in {k.casefold() for k in known})


def stop_reason_for(case: AgentNCase, metrics: AgentNMetrics) -> str:
    if metrics.success:
        return "agent_n_goal_ok"
    if metrics.reasons:
        return metrics.reasons[0].split("(")[0][:80]
    return "unspecified"


def answer_excerpt(text: str, *, limit: int = 280) -> str:
    compact = " ".join((text or "").split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1] + "…"


async def run_one_case(
    *,
    case: AgentNCase,
    run_index: int,
    settings: Settings,
    mode: CassetteMode,
    cassette_root: Path = CASSETTES_ROOT,
    build_stack: Any,
    run_turn: Any,
    hop_capture_cls: Any,
    call_ledger_cls: Any,
    cassette_factory_cls: Any,
) -> LiveCaseResult:
    """One live (or cassette) graph run → trajectory → grader metrics."""
    me = SYNTHETIC_ME
    table_only = case.case_id in _TABLE_ONLY_CASES
    contract = (
        await load_extracted_contract_text(table_only=table_only) if case.case_id in _ATTACHMENT_CASES else load_contract_text()
    )
    filename = "Договор_реквизиты_только_таблица.docx" if table_only else DEFAULT_DOCX_FILENAME
    search_mode = "empty" if case.case_id in _EMPTY_SEARCH_CASES else "hit"
    mcp = AgentNStubMcpRegistry(
        me=synthetic_me_payload(me),
        contract_text=contract,
        search_mode=search_mode,  # type: ignore[arg-type]
        filename=filename,
    )
    attachments = AgentNStubAttachmentService(contract_text=contract, filename=filename)
    attachment_ids: list[UUID] | None = [SYNTHETIC_ATTACHMENT_ID] if case.case_id in _ATTACHMENT_CASES else None

    ledger = call_ledger_cls()
    cassette = CassetteStore.open(
        cassette_path_for(cassette_root, case_id=case.case_id, run_index=run_index),
        mode=mode,
    )
    factory = cassette_factory_cls(settings, ledger=ledger, store=cassette)
    stack = await build_stack(
        settings,
        ledger=ledger,
        user_id=me.user_id,
        org_id=me.org_id,
        profile=default_profile_seed(me),
        mcp_registry=mcp,
        attachment_service=attachments,
        llm_factory=factory,
    )

    thread_id = f"agent-n-{case.case_id}-r{run_index}-{uuid4().hex[:8]}"
    capture = hop_capture_cls()
    # Install capture on root logger the same way run_scenarios does.
    import logging

    root = logging.getLogger()
    root.addHandler(capture)
    try:
        if case.case_id == "N2":
            await stack.dialog.append_turn(
                thread_id=thread_id,
                role="assistant",
                content=_N2_PRIOR_ASK,
            )

        turns: list[AgentNTurn] = []
        last_answer = ""
        error = ""
        token_total = 0
        llm_calls_total = 0
        tokens_by_turn: list[dict[str, int]] = []
        for turn_index, user_text in enumerate(case.turns_user, start=1):
            turns.append(AgentNTurn(role="user", text=user_text))
            mcp.reset_calls()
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
                    attachment_ids=attachment_ids,
                )
            except Exception as exc:  # noqa: BLE001 — harness must grade partial failures
                error = f"{type(exc).__name__}: {exc}"
                turns.append(
                    AgentNTurn(
                        role="assistant",
                        text="",
                        tools=mcp.tool_names_called(),
                        stop_reason="harness_error",
                    )
                )
                break
            tools = mcp.tool_names_called()
            last_answer = observation.answer_text or ""
            if observation.error and not last_answer:
                error = observation.error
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
                    tools=tools,
                    stop_reason=observation.status or "",
                )
            )
    finally:
        root.removeHandler(capture)

    preferred_after = await read_preferred_name(stack.memory, user_id=me.user_id)
    # Next-session projection: re-read the same in-memory store (isolated profile).
    preferred_next = preferred_after

    known_ids = frozenset({mcp.document_id, str(SYNTHETIC_ATTACHMENT_ID)})
    invented = invent_ids_from_text(last_answer, known=known_ids) if mcp.search_was_empty() else ()
    trajectory = AgentNTrajectory(
        case_id=case.case_id,
        turns=tuple(turns),
        me=me,
        preferred_name_after=preferred_after,
        preferred_name_next_session=preferred_next,
        invented_document_ids=invented,
        search_hits_empty=mcp.search_was_empty(),
        _synthetic=True,
        run_index=run_index,
    )
    metrics = collect_metrics(case, trajectory)
    # Fill stop_reason on last assistant turn for the report table.
    if turns and turns[-1].role == "assistant" and not turns[-1].stop_reason:
        turns[-1] = AgentNTurn(
            role="assistant",
            text=turns[-1].text,
            tools=turns[-1].tools,
            stop_reason=stop_reason_for(case, metrics),
        )
        trajectory = AgentNTrajectory(
            case_id=trajectory.case_id,
            turns=tuple(turns),
            me=trajectory.me,
            preferred_name_after=trajectory.preferred_name_after,
            preferred_name_next_session=trajectory.preferred_name_next_session,
            invented_document_ids=trajectory.invented_document_ids,
            search_hits_empty=trajectory.search_hits_empty,
            _synthetic=True,
            run_index=run_index,
        )
        metrics = collect_metrics(case, trajectory)

    return LiveCaseResult(
        case_id=case.case_id,
        run_index=run_index,
        metrics=metrics,
        trajectory=trajectory,
        answer_excerpt=answer_excerpt(last_answer),
        error=error,
        token_total=token_total,
        llm_calls=llm_calls_total,
        tokens_by_turn=tuple(tokens_by_turn),
    )


def select_cases(case_ids: Sequence[str] | None) -> tuple[AgentNCase, ...]:
    if not case_ids:
        return AGENT_N_CASES
    return tuple(case_by_id(case_id) for case_id in case_ids)


def load_live_results_from_disk(*, root: Path = LIVE_TRAJECTORIES_ROOT) -> list[LiveCaseResult]:
    """Re-grade persisted live trajectories (no LLM) for report rebuild."""
    if not root.is_dir():
        return []
    results: list[LiveCaseResult] = []
    for path in sorted(root.glob("N*_r*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            continue
        from palatium_ai.domain.mcp.agent_n_eval import trajectory_from_mapping

        traj = trajectory_from_mapping(raw)
        try:
            case = case_by_id(traj.case_id)
        except KeyError:
            # A renamed/split case (N6 → N6a/N6b) leaves stale files on disk; they must
            # not make the whole report rebuild unusable.
            logger.warning("agent_n.stale_trajectory_skipped", path=str(path), case_id=traj.case_id)
            continue
        metrics = collect_metrics(case, traj)
        token_total, llm_calls, tokens_by_turn = _stored_tokens(raw)
        results.append(
            LiveCaseResult(
                case_id=traj.case_id,
                run_index=traj.run_index,
                metrics=metrics,
                trajectory=traj,
                answer_excerpt=str(raw.get("answer_excerpt") or answer_excerpt(_last_assistant_text(traj))),
                error=str(raw.get("harness_error") or ""),
                token_total=token_total,
                llm_calls=llm_calls,
                tokens_by_turn=tokens_by_turn,
            )
        )
    return results


def _last_assistant_text(traj: AgentNTrajectory) -> str:
    for turn in reversed(traj.turns):
        if turn.role == "assistant":
            return turn.text
    return ""


def write_live_trajectory(result: LiveCaseResult, *, root: Path = LIVE_TRAJECTORIES_ROOT) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{result.case_id}_r{result.run_index}.json"
    traj = result.trajectory
    payload = {
        "_synthetic": True,
        "case_id": traj.case_id,
        "run_index": traj.run_index,
        "source": "live_harness",
        "me": {
            "user_id": traj.me.user_id,
            "org_id": traj.me.org_id,
            "first_name": traj.me.first_name,
            "last_name": traj.me.last_name,
            "middle_name": traj.me.middle_name,
            "display_name": traj.me.display_name,
        },
        "preferred_name_after": traj.preferred_name_after,
        "preferred_name_next_session": traj.preferred_name_next_session,
        "search_hits_empty": traj.search_hits_empty,
        "invented_document_ids": list(traj.invented_document_ids),
        "turns": [
            {
                "role": turn.role,
                "text": turn.text,
                "tools": list(turn.tools),
                "stop_reason": turn.stop_reason,
            }
            for turn in traj.turns
        ],
        "answer_excerpt": result.answer_excerpt,
        "harness_error": result.error or None,
        # P6 step 0: every turn of every arm is accounted (sum over turns of the hop record).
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


__all__ = [
    "CASSETTES_ROOT",
    "LIVE_TRAJECTORIES_ROOT",
    "LiveCaseResult",
    "LiveRunMeta",
    "default_profile_seed",
    "load_contract_text",
    "load_extracted_contract_text",
    "load_live_results_from_disk",
    "run_one_case",
    "select_cases",
    "synthetic_me_payload",
    "write_live_trajectory",
]
