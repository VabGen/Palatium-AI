"""Probe: which node decided the route for the degraded 'привет' turn."""

from __future__ import annotations

import asyncio
import json
import sys

sys.path.insert(0, r"d:\project\palatium-ai")

from structlog.testing import capture_logs

from palatium_ai.application.orchestration import nodes
from palatium_ai.domain.policies.intent_retry import IntentRetryGate
from tests.contract.test_intent_retry_grants_one_retry import _build_service, _run


async def main() -> None:
    nodes.current_intent_retry_gate = lambda: IntentRetryGate(reason="missing", calibration=None)
    service, _llm = _build_service(intent_contents=["не json", json.dumps({"task_kind": "social_conversation"})])
    with capture_logs() as logs:
        await service.process(
            text="привет",
            thread_id="thread-probe",
            task_id="task-probe",
            user_id="user-probe",
            org_id="org-probe",
        )
    for entry in logs:
        event = str(entry.get("event"))
        if any(token in event for token in ("route", "handoff", "weav", "strategy", "intent", "continuity")):
            print({k: v for k, v in entry.items() if k not in {"timestamp", "log_level"}})


asyncio.run(main())
