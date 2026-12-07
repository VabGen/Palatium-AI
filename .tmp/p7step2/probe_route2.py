"""Probe: routing axes for the degraded 'привет' turn (patch before graph build)."""

from __future__ import annotations

import asyncio
import json
import sys

sys.path.insert(0, r"d:\project\palatium-ai")

from palatium_ai.application.orchestration import nodes, selectors
from palatium_ai.application.orchestration.snapshot import OrchestrationSnapshot
from palatium_ai.domain.policies.intent_retry import IntentRetryGate
from palatium_ai.domain.policies.answer_source import information_need_for


def main() -> None:
    original = nodes.route_after_context

    def spy(state):
        snapshot = OrchestrationSnapshot.from_state(state)
        source = selectors.resolved_answer_source(state)
        print(
            "ROUTE",
            {
                "task_kind": snapshot.task_kind,
                "strategy": snapshot.selected_strategy,
                "answer_source": source,
                "need": information_need_for(source),
                "grounding": selectors.resolved_grounding(state),
                "focus": selectors.resolved_attachment_focus(state),
                "uploads_in_scope": selectors.uploads_in_scope(state),
                "requires_mcp": state.get("classification") and state["classification"].output.requires_mcp,
            },
        )
        return original(state)

    nodes.route_after_context = spy

    from tests.contract.test_intent_retry_grants_one_retry import _build_service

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
