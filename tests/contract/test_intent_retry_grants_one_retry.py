# tests/contract/test_intent_retry_grants_one_retry.py

"""T-R1b: the narrow row affords exactly one Intent retry — and the writer once.

The R1 reserve exists for this: ``social_conversation`` and ``response_formatting`` carry
``max_llm_calls: 3`` so the turn can spend ``intent`` + ``intent`` + ``formatter``. The graph
contract is the call *sequence*, not the ceiling alone:

| Turn | Calls |
|---|---|
| healthy | ``intent_classifier``, ``formatter`` (2) |
| one invalid-JSON classification | ``intent_classifier``, ``intent_classifier``, ``formatter`` (3) |

The third writer call is never spent twice: a second failure ends the turn degraded, it does
not ask a third time (``_intent_with_one_retry``).

The open gate is injected (``nodes.current_intent_retry_gate``) because the shipped block is
absent by design until D10 — the gate's own wiring is pinned in
``test_intent_retry_gate.py``. Without the injection the same flaky turn must stay at 2
calls, which is the fail-closed repro at the end of this file.
"""

from __future__ import annotations

import json

from collections.abc import Iterable

import pytest

from prometheus_client import REGISTRY
from structlog.testing import capture_logs

from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.agents.intent_classifier import INTENT_CLASSIFIER_CONFIG, IntentClassifierAgent
from palatium_ai.application.orchestration import policy
from palatium_ai.application.orchestration.agent_registry import GraphAgents
from palatium_ai.application.orchestration.graph import build_agent_graph
from palatium_ai.application.services.intent_service import IntentService
from palatium_ai.domain.policies.intent_retry import IntentRetryCalibration, IntentRetryGate
from tests.conftest import (
    FakeDialogTurnStore,
    FakeLLMPort,
    SequentialFakeLLMPort,
    make_analyst_agent,
    make_coder_agent,
    make_continuation_agent,
    make_critic_agent,
    make_formatter_agent,
    make_graph_checkpointer,
    make_memory_hitl_stack,
    make_researcher_agent,
    make_supervisor_agent,
    make_weaving_agent,
)

_USER = "user-retry"
_ORG = "org-retry"
_ROW = "social_conversation"

_SOCIAL = json.dumps(
    {
        "task_kind": _ROW,
        "requires_mcp": False,
        "candidate_capabilities": [],
        "grounding": "none",
        "confidence": 0.9,
        "reasoning": "greeting",
    }
)
#: ``parse_classifier_output`` raises ``ValueError`` on this — the D9-2 ``invalid_json`` kind.
_INVALID = "не json"
_TEXT = "Привет! Чем могу помочь?"


def _formatter_json(text: str) -> str:
    return json.dumps(
        {
            "schema_version": 1,
            "locale": "ru-RU",
            "title": None,
            "blocks": [{"type": "paragraph", "text": text}],
            "actions": [],
            "meta": {"confidence": 0.9, "requires_review": False, "source_refs": []},
        }
    )


class _FakeSessionService:
    async def touch_session(self, **_kwargs: object) -> None:
        return None

    async def assert_thread_access(self, **_kwargs: object) -> None:
        return None

    async def get_session(self, **_kwargs: object) -> object:
        return None


def _build_service(*, intent_contents: list[str]) -> tuple[IntentService, SequentialFakeLLMPort]:
    intent_llm = SequentialFakeLLMPort(intent_contents)
    intent_agent = IntentClassifierAgent(Harness(llm=intent_llm), INTENT_CLASSIFIER_CONFIG)  # type: ignore[arg-type]
    graph_harness = Harness(llm=FakeLLMPort("{}"))
    graph = build_agent_graph(
        GraphAgents(
            continuation_agent=make_continuation_agent(harness=graph_harness),
            intent_agent=intent_agent,
            supervisor_agent=make_supervisor_agent(graph_harness),
            weaving_agent=make_weaving_agent(harness=graph_harness),
            researcher_agent=make_researcher_agent(FakeLLMPort("{}"), harness=graph_harness),
            coder_agent=make_coder_agent(harness=graph_harness),
            analyst_agent=make_analyst_agent(harness=graph_harness),
            critic_agent=make_critic_agent(FakeLLMPort("{}")),
            formatter_agent=make_formatter_agent(FakeLLMPort(_formatter_json(_TEXT))),
        ),
        harness=graph_harness,
        checkpointer=make_graph_checkpointer(),
    )
    _save, _forget, port, hitl, _handler = make_memory_hitl_stack()
    service = IntentService(
        graph,  # type: ignore[arg-type]
        session_service=_FakeSessionService(),  # type: ignore[arg-type]
        hitl_service=hitl,  # type: ignore[arg-type]
        memory_port=port,  # type: ignore[arg-type]
        dialog_turn_store=FakeDialogTurnStore(),  # type: ignore[arg-type]
    )
    return service, intent_llm


def _calls(logs: Iterable[dict[str, object]]) -> list[str]:
    return [str(entry.get("agent")) for entry in logs if entry.get("event") == "harness.llm_call"]


def _open_gate() -> IntentRetryGate:
    """A gate whose numbers fit the narrowest shipped row (``capability_discovery`` 2 000 ms)."""
    return IntentRetryGate(
        reason=None,
        calibration=IntentRetryCalibration(
            measured_at="2026-11-20",
            max_age_days=30,
            model="test-model",
            p95_classifier_ms=400,
            p95_writer_floor_ms=600,
        ),
    )


def _metric(name: str, labels: dict[str, str]) -> float:
    return float(REGISTRY.get_sample_value(name, labels) or 0.0)


async def _run(service: IntentService, *, task_id: str) -> list[dict[str, object]]:
    with capture_logs() as logs:
        await service.process(
            text="привет",
            thread_id=f"thread-{task_id}",
            task_id=task_id,
            user_id=_USER,
            org_id=_ORG,
        )
    return [dict(entry) for entry in logs]


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_healthy_narrow_turn_spends_two_calls_and_no_retry() -> None:
    service, intent_llm = _build_service(intent_contents=[_SOCIAL])
    retried_before = _metric("palatium_intent_retry_total", {"outcome": "retried"})

    logs = await _run(service, task_id="task-healthy")

    assert _calls(logs) == ["intent_classifier", "formatter"]
    assert len(intent_llm.calls) == 1, "a healthy classification must not be re-asked"
    assert _metric("palatium_intent_retry_total", {"outcome": "retried"}) == retried_before


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_one_invalid_json_classification_costs_exactly_one_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-R1b: intent, intent, formatter — and the writer still writes once."""
    monkeypatch.setattr(
        "palatium_ai.application.orchestration.nodes.current_intent_retry_gate",
        _open_gate,
    )
    service, intent_llm = _build_service(intent_contents=[_INVALID, _SOCIAL])
    retried_before = _metric("palatium_intent_retry_total", {"outcome": "retried"})
    degraded_before = _metric("palatium_intent_degraded_total", {"reason": "invalid_json"})

    logs = await _run(service, task_id="task-retry")

    assert _calls(logs) == ["intent_classifier", "intent_classifier", "formatter"], (
        "the retry must be the classifier's second call and the writer's only call"
    )
    assert len(intent_llm.calls) == 2, "exactly one retry — never a third attempt"
    # D9-2: the second classifier attempt is +1 llm_calls on the turn meter relative to a
    # healthy single classification (attempts are counted at the harness request boundary).
    assert len(intent_llm.calls) - 1 == 1
    assert _metric("palatium_intent_retry_total", {"outcome": "retried"}) == retried_before + 1
    assert _metric("palatium_intent_degraded_total", {"reason": "invalid_json"}) == degraded_before, (
        "a successful retry is not a degradation"
    )


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_projection_over_the_narrowest_row_skips_the_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-R1c at graph level: ``latency_guard`` is visible as ``not_retryable`` + degraded.

    The calibration is open and fresh, but its p95s cannot fit even the narrowest bound row
    (``capability_discovery`` 2 000 ms): 5 000 + 5 000 ms. The node must not spend the call
    and must label the turn, so the 2 %-share rule can see why the retry never helps.
    """
    monkeypatch.setattr(
        "palatium_ai.application.orchestration.nodes.current_intent_retry_gate",
        lambda: IntentRetryGate(
            reason=None,
            calibration=IntentRetryCalibration(
                measured_at="2026-11-20",
                max_age_days=30,
                model="test-model",
                p95_classifier_ms=5_000,
                p95_writer_floor_ms=5_000,
            ),
        ),
    )
    service, intent_llm = _build_service(intent_contents=[_INVALID, _SOCIAL])
    not_retryable_before = _metric("palatium_intent_retry_total", {"outcome": "not_retryable"})
    guard_before = _metric("palatium_intent_degraded_total", {"reason": "latency_guard"})

    logs = await _run(service, task_id="task-latency-guard")

    assert _calls(logs) == ["intent_classifier", "formatter"]
    assert len(intent_llm.calls) == 1, "a retry that would overshoot the row is not spent"
    assert _metric("palatium_intent_retry_total", {"outcome": "not_retryable"}) == not_retryable_before + 1
    assert _metric("palatium_intent_degraded_total", {"reason": "latency_guard"}) == guard_before + 1


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_closed_gate_does_not_retry_the_same_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fail-closed: without a calibration the turn keeps today's 2-call behaviour.

    D10 shipped the block, so the closed state is driven through the same injected-gate seam
    the open-gate repros use, rather than through the shipped table. The first assertion
    keeps the other half honest: if a later change drops the block, this repro would be
    testing a state the product no longer has.
    """
    assert policy.shipped_policy().intent_retry is not None, (
        "D10 ships a calibrated block; a tree without it is the pre-D10 state, not this test"
    )
    monkeypatch.setattr(
        "palatium_ai.application.orchestration.nodes.current_intent_retry_gate",
        lambda: IntentRetryGate(reason="missing", calibration=None),
    )
    service, intent_llm = _build_service(intent_contents=[_INVALID, _SOCIAL])
    not_retryable_before = _metric("palatium_intent_retry_total", {"outcome": "not_retryable"})

    logs = await _run(service, task_id="task-closed-gate")

    assert _calls(logs) == ["intent_classifier", "formatter"]
    assert len(intent_llm.calls) == 1, "a closed gate must not spend a second call"
    assert _metric("palatium_intent_retry_total", {"outcome": "not_retryable"}) == not_retryable_before + 1
