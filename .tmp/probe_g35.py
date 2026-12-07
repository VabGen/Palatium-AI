"""One-off diagnostic: run one G case live and print the measured axes."""

from __future__ import annotations

import asyncio
import json
import sys

from pathlib import Path

_SCRIPTS = Path("scripts").resolve()
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from scenario_observe import HopLogCapture, read_state, run_turn  # noqa: E402
from scenario_ports import CallLedger  # noqa: E402
from scenario_stack import (  # noqa: E402
    ScenarioLLMFactory,
    build_scenario_stack,
    configure_logging,
    load_env_file,
)

from palatium_ai.application.agents.evals.agent_g.live_runner import run_one_case  # noqa: E402
from palatium_ai.application.agents.evals.agent_g.suite import suite_by_name  # noqa: E402
from palatium_ai.core.config.settings import Settings  # noqa: E402
from palatium_ai.domain.mcp.agent_g_eval import case_by_id  # noqa: E402


async def main(case_id: str, run_index: int) -> None:
    load_env_file(Path("env/.env"))
    settings = Settings()
    configure_logging(settings)
    suite = suite_by_name("test")
    result = await run_one_case(
        case=case_by_id(case_id),
        run_index=run_index,
        settings=settings,
        build_stack=build_scenario_stack,
        run_turn=run_turn,
        read_state=read_state,
        hop_capture_cls=HopLogCapture,
        call_ledger_cls=CallLedger,
        llm_factory_cls=ScenarioLLMFactory,
        suite=suite,
    )
    print(
        json.dumps(
            {
                "case_id": result.case_id,
                "success": result.metrics.success,
                "reasons": list(result.metrics.reasons),
                "source_requested": result.metrics.source_requested,
                "requires_review": result.metrics.requires_review,
                "turns": [
                    {
                        "role": turn.role,
                        "task_kind": turn.task_kind,
                        "answer_source": turn.answer_source,
                        "requires_review": turn.requires_review,
                        "text": turn.text[:400],
                    }
                    for turn in result.trajectory.turns
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "G35", int(sys.argv[2]) if len(sys.argv) > 2 else 1))
