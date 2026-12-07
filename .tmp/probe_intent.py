"""Probe: which task_kind/execution plan the N6a EDMS chain gets on the live graph."""

from __future__ import annotations

import asyncio
import json
import os
import sys

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

os.environ["LOG_JSON"] = "1"
os.environ["RESPONSE_CACHE_ENABLED"] = "false"
os.environ.setdefault("MCP_SERVERS", "")

from scenario_observe import HopLogCapture, read_state, read_turn_state, run_turn  # noqa: E402
from scenario_ports import CallLedger  # noqa: E402
from scenario_stack import ScenarioLLMFactory, build_scenario_stack, configure_logging, load_env_file  # noqa: E402

from palatium_ai.application.agents.evals.agent_n.live_attachments import AgentNStubAttachmentService  # noqa: E402
from palatium_ai.application.agents.evals.agent_n.live_mcp import SYNTHETIC_ATTACHMENT_ID, AgentNStubMcpRegistry  # noqa: E402
from palatium_ai.application.agents.evals.agent_n.live_runner import (  # noqa: E402
    default_profile_seed,
    load_extracted_contract_text,
    synthetic_me_payload,
)
from palatium_ai.core.config.settings import Settings  # noqa: E402
from palatium_ai.domain.mcp.agent_n_eval import SYNTHETIC_ME, case_by_id  # noqa: E402

load_env_file(ROOT / "env" / ".env")
settings = Settings()
configure_logging(settings)


async def main() -> int:
    case = case_by_id("N6a")
    me = SYNTHETIC_ME
    contract = await load_extracted_contract_text()
    mcp = AgentNStubMcpRegistry(
        me=synthetic_me_payload(me),
        contract_text=contract,
        search_mode="hit",
    )
    attachments = AgentNStubAttachmentService(contract_text=contract)
    ledger = CallLedger()
    factory = ScenarioLLMFactory(settings, ledger=ledger)
    stack = await build_scenario_stack(
        settings,
        ledger=ledger,
        user_id=me.user_id,
        org_id=me.org_id,
        profile=default_profile_seed(me),
        mcp_registry=mcp,
        attachment_service=attachments,
        llm_factory=factory,
    )
    capture = HopLogCapture()
    import logging

    logging.getLogger().addHandler(capture)
    thread_id = "probe-n6a"
    task_id = "probe-n6a-t1"
    obs = await run_turn(
        stack.service,
        text=case.turns_user[0],
        thread_id=thread_id,
        task_id=task_id,
        user_id=stack.user_id,
        org_id=stack.org_id,
        capture=capture,
        scenario_id="N6a",
        turn_index=1,
    )
    values = await read_state(stack.graph, thread_id=thread_id, task_id=task_id)
    view = read_turn_state(values)
    bundle = values.get("context_bundle")
    packet = None
    try:
        packet = bundle.output.context_packet  # type: ignore[union-attr]
    except Exception:
        packet = None
    summary = {
        "status": obs.status,
        "error": obs.error,
        "tools": mcp.tool_names_called(),
        "answer": obs.answer_text[:300],
        "kind": view.kind,
        "budget": view.budget_exhausted,
        "requires_review": view.requires_review,
        "state_keys": sorted(values.keys()),
    }
    if packet is not None:
        summary.update(
            {
                "packet_task_kind": packet.task_kind,
                "packet_requires_mcp": packet.requires_mcp,
                "packet_caps": list(packet.candidate_capabilities),
                "packet_strategy": packet.execution_plan.strategy,
                "packet_tool": [packet.execution_plan.server_name, packet.execution_plan.tool_name],
                "packet_grounding": packet.grounding,
                "packet_answer_source": packet.answer_source,
                "packet_user_text": packet.user_text,
            }
        )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


raise SystemExit(asyncio.run(main()))
