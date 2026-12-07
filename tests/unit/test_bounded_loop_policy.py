# tests/unit/test_bounded_loop_policy.py

"""ADR 0033: the loop's budget lives in ``policy.yaml``; the flag is opt-in and off.

Three properties are asserted here because each one, if wrong, turns a bounded planner
into an unbounded one: the shipped table grants a budget for exactly one intent, the loop
can never outplan its intent row's hop ceiling, and the pre-delivery verifier has exactly
one retry before the honest exit.
"""

from __future__ import annotations

import pytest

from palatium_ai.application.agents.researcher.bounded_loop import judge_delivery
from palatium_ai.application.orchestration.policy import (
    PolicyTable,
    PolicyViolationError,
    load_policy,
    shipped_policy,
    tool_selection_budget,
    turn_policy,
    turn_policy_with_tool_loop,
    validate_policy,
)
from palatium_ai.core.config.orchestration import OrchestrationConfig
from palatium_ai.core.observability.tool_selection_trace import (
    record_tool_selection,
    tool_selection_trace_fields,
    tool_selection_trace_scope,
)
from palatium_ai.domain.agents.messages import AgentOutput
from palatium_ai.domain.agents.researcher import ResearcherOutput
from palatium_ai.domain.turn.task_state import TaskState, TaskStatePolicy


def _table_with_budget(**overrides: object) -> PolicyTable:
    raw = load_policy().model_dump()
    budget = dict(raw["tool_selection"]["intents"]["knowledge_request"])
    budget.update(overrides)
    raw["tool_selection"]["intents"]["knowledge_request"] = budget
    return PolicyTable.model_validate(raw)


def _goal(text: str) -> TaskState:
    return TaskStatePolicy.apply_user_turn(None, thread_id="t", user_text=text)


def _answer(summary: str, *, findings: int = 1, status: str = "success") -> AgentOutput:
    body = ResearcherOutput(summary=summary, confidence=0.6)
    if findings:
        from palatium_ai.domain.agents.researcher import ResearcherFinding

        body = body.model_copy(
            update={
                "findings": tuple(
                    ResearcherFinding(claim=f"утверждение {index}", quote="дословная цитата из файла")
                    for index in range(findings)
                )
            }
        )
    return AgentOutput(task_id=_TASK_ID, status=status, confidence=0.6, output=body)


_TASK_ID = __import__("uuid").UUID("aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")


def test_shipped_table_grants_one_loop_intent() -> None:
    table = shipped_policy()
    assert table.tool_selection is not None
    assert set(table.tool_selection.intents) == {"knowledge_request"}
    budget = table.tool_selection.intents["knowledge_request"]
    assert budget.max_tool_hops <= table.intents["knowledge_request"].max_tool_hops
    assert budget.max_llm_calls >= 2


def test_absent_key_means_no_allowance() -> None:
    assert tool_selection_budget("multi_step_workflow") is None
    assert turn_policy_with_tool_loop("multi_step_workflow") is None
    assert tool_selection_budget("knowledge_request") is not None


def test_turn_policy_with_loop_raises_calls_and_latency_only() -> None:
    base = turn_policy("knowledge_request")
    budget = tool_selection_budget("knowledge_request")
    assert budget is not None
    raised = turn_policy_with_tool_loop("knowledge_request")
    assert raised is not None
    assert raised.max_llm_calls == base.max_llm_calls + budget.max_llm_calls
    assert raised.latency_budget_ms == base.latency_budget_ms + budget.max_extra_latency_ms
    assert raised.max_tool_hops == base.max_tool_hops
    assert raised.strategy == base.strategy
    assert raised.budget_exhausted_writer == "honest_exit"


def test_loop_may_not_outplan_the_intent_row() -> None:
    table = _table_with_budget(max_tool_hops=turn_policy("knowledge_request").max_tool_hops + 1)
    with pytest.raises(PolicyViolationError, match="max_tool_hops"):
        validate_policy(table)


def test_loop_requires_a_retrieval_row() -> None:
    raw = load_policy().model_dump()
    raw["tool_selection"]["intents"]["tool_execution"] = raw["tool_selection"]["intents"]["knowledge_request"]
    with pytest.raises(PolicyViolationError, match="retrieve_then_reason"):
        validate_policy(PolicyTable.model_validate(raw))


def test_flag_is_off_by_default() -> None:
    assert OrchestrationConfig().bounded_tool_selection is False


def test_flag_reads_the_env_alias(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ORCHESTRATION_BOUNDED_TOOL_SELECTION", "true")
    assert OrchestrationConfig().bounded_tool_selection is True


def test_trace_fields_are_empty_outside_a_turn() -> None:
    assert tool_selection_trace_fields() == {}


def test_trace_records_stop_reason_and_steps() -> None:
    with tool_selection_trace_scope():
        record_tool_selection(
            stop_reason="goal_satisfied",
            hops=2,
            llm_calls=3,
            tokens=1234,
            steps=("edms.search_documents", "platform.read_attachment"),
            verdict="held",
        )
        fields = tool_selection_trace_fields()
    assert fields["tool_selection_stop"] == "goal_satisfied"
    assert fields["tool_selection_hops"] == 2
    assert fields["tool_selection_tokens"] == 1234
    assert fields["tool_selection_steps"] == ["edms.search_documents", "platform.read_attachment"]
    assert fields["tool_selection_verdict"] == "held"
    assert tool_selection_trace_fields() == {}


def test_verifier_passes_an_answer_that_holds_the_goal() -> None:
    goal = _goal("какие реквизиты договора с ООО Ромашка")
    output = _answer("Реквизиты договора с ООО Ромашка: УНП 190000000.")
    assert judge_delivery(output, goal=goal, evidence_chars=5_000).action == "pass"


def test_verifier_retries_an_answer_off_the_goal() -> None:
    goal = _goal("какие реквизиты договора с ООО Ромашка")
    output = _answer("Сегодня хорошая погода, гуляйте больше.")
    verdict = judge_delivery(output, goal=goal, evidence_chars=5_000)
    assert verdict.action == "retry"
    assert verdict.code == "goal_not_held"
    assert verdict.hint


def test_verifier_retries_a_refusal_over_evidence() -> None:
    goal = _goal("на какую сумму счёт")
    output = _answer("Сумма счёта: 1 200 BYN.", findings=0)
    verdict = judge_delivery(output, goal=goal, evidence_chars=5_000)
    assert verdict.action == "retry"
    assert verdict.code == "refusal_over_evidence"


def test_verifier_passes_a_short_body_without_findings() -> None:
    goal = _goal("на какую сумму счёт")
    output = _answer("Сумма счёта: 1 200 BYN.", findings=0)
    assert judge_delivery(output, goal=goal, evidence_chars=40).action == "pass"


def test_verifier_does_not_retry_an_honest_empty_over_no_evidence() -> None:
    # N6b: the empty search's honest answer cannot carry the goal's words; a retry would
    # mint a guess over zero evidence, so the verdict must be a pass (ADR 0033).
    goal = _goal("найди договор с Ромашка и покажи реквизиты")
    output = _answer("По запросу нет данных в доступных источниках.", findings=0)
    assert judge_delivery(output, goal=goal, evidence_chars=32).action == "pass"


def test_verifier_passes_the_pipelines_own_failure() -> None:
    goal = _goal("какие реквизиты договора")
    failure = AgentOutput(
        task_id=_TASK_ID,
        status="failure",
        confidence=0.0,
        output=ResearcherOutput(summary="(no output)", confidence=0.0),
    )
    assert judge_delivery(failure, goal=goal, evidence_chars=0).action == "pass"
