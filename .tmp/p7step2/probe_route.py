"""Probe: what the router saw for the degraded 'привет' turn."""

from __future__ import annotations

import asyncio
import json
import sys

sys.path.insert(0, r"d:\project\palatium-ai")

from palatium_ai.application.orchestration import nodes, selectors
from palatium_ai.application.orchestration.snapshot import OrchestrationSnapshot
from palatium_ai.domain.policies.intent_retry import IntentRetryGate
from tests.contract.test_intent_retry_grants_one_retry import _build_service


def main() -> None:
    original = nodes.route_after_context

    def spy(state):
        snapshot = OrchestrationSnapshot.from_state(state)
        print(
            "ROUTE",
            {
                "task_kind": snapshot.task_kind,
                "strategy": snapshot.selected_strategy,
                "answer_source": selectors.resolved_answer_source(state),
                "grounding": selectors.resolved_grounding(state),
                "uploads_in_scope": selectors.uploads_in_scope(state),
                "requires_clarification": state.get("requires_clarification"),
            },
        )
        return original(state)

    nodes.route_after_context = spy

    async def run() -> None:
        nodes.current_intent_retry_gate = lambda: IntentRetryGate(reason="missing", calibration=None)
        service, _llm = _build_service(intent_contents=["не json", json.dumps({"task_kind": "social_conversation"})])
        await service.process(
            text="привет",
            thread_id="thread-probe",
            task_id="task-probe",
            user_id="user-probe",
            org_id="org-probe",
        )

    asyncio.run(run())


main()
