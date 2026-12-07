"""Probe: dump supervisor route + classification on the degraded 'привет' turn."""

from __future__ import annotations

import asyncio
import json
import sys

sys.path.insert(0, r"d:\project\palatium-ai")

from palatium_ai.application.orchestration import nodes, selectors
from palatium_ai.domain.policies.intent_retry import IntentRetryGate


def main() -> None:
    original = nodes.route_after_context

    def spy(state):
        routing = state.get("routing")
        cls = state.get("classification")
        out = cls.output if cls is not None else None
        print(
            "STATE",
            {
                "route": getattr(getattr(routing, "output", None), "route", None),
                "task_kind": getattr(out, "task_kind", None),
                "confidence": getattr(out, "confidence", None),
                "grounding": getattr(out, "grounding", None),
                "grounding_reason": getattr(out, "grounding_reason", None),
                "has_thread_files": state.get("has_thread_files"),
                "untrusted": bool((state.get("untrusted_context") or "").strip()),
                "requires_clarification": state.get("requires_clarification"),
                "clarification_reason": state.get("clarification_reason"),
                "resolved_grounding": selectors.resolved_grounding(state),
                "strategy": selectors.selected_strategy(state),
                "need": selectors.resolved_answer_source(state),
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
