# tests/unit/test_scenario_observe_state.py

"""The scenario observer must read route facts from a *revived* checkpoint, not only a dict.

Regression this pins: ``JsonPlusSerializer`` restores ``IntentTaskResult`` as a pydantic
instance (the checkpoint allowlist exists for exactly that), so a dict-only projection
reported ``kind=None`` for every turn. ``None`` kind then failed the scenario's
``kind`` check and could not be matched against the 2026-11-18 ceilings — the report
looked like "unknown model route" instead of "social turn".
"""

from __future__ import annotations

import importlib.util
import sys

from types import ModuleType

from palatium_ai.domain.agents.intent import IntentTaskResult
from palatium_ai.domain.types.intent import IntentClassifierOutput
from tests.support.invariants import REPO_ROOT

_SCRIPT = REPO_ROOT / "scripts" / "scenario_observe.py"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("scenario_observe", _SCRIPT)
    assert spec is not None, f"cannot load {_SCRIPT}"
    assert spec.loader is not None, f"cannot load {_SCRIPT}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


script = _load_script()


def _classification() -> IntentTaskResult:
    return IntentTaskResult(
        task_id="t-1",
        agent_role="intent_classifier",
        status="success",
        confidence=0.95,
        requires_review=False,
        output=IntentClassifierOutput(
            task_kind="social_conversation",
            requires_mcp=False,
            confidence=0.95,
            reasoning="greeting",
        ),
    )


def test_state_reader_accepts_revived_model() -> None:
    state = script.read_turn_state({"classification": _classification()})

    assert state.kind == "social_conversation"
    assert state.requires_review is False


def test_state_reader_accepts_plain_dicts() -> None:
    state = script.read_turn_state(
        {
            "classification": {
                "output": {"task_kind": "knowledge_request", "continuation_kind": "new_topic"},
                "requires_review": True,
            },
            "budget_exhausted": "latency",
        },
    )

    assert state.kind == "knowledge_request"
    assert state.continuation_kind == "new_topic"
    assert state.requires_review is True
    assert state.budget_exhausted == "latency"


def test_state_reader_tolerates_an_absent_classification() -> None:
    state = script.read_turn_state({})

    assert state.kind is None
    assert state.continuation_kind is None
    assert state.budget_exhausted is None


def test_baseline_resolves_a_social_ceiling_by_kind() -> None:
    baseline = script.load_fixture_baseline(REPO_ROOT / "tests" / "golden" / "fixtures" / "turn_hops_2026-11-18.json")

    ceiling = baseline.ceiling_for("social_conversation")

    assert ceiling is not None
    assert ceiling.max_llm_calls == 1
    assert ceiling.latency_budget_ms == 1500
    # Median over social_01..03 in the fixture: 4050/11368/3296 → 4050.
    assert baseline.baseline_ms("social_conversation") == 4050
    assert baseline.baseline_ms("no_such_kind") is None


def test_whitelisted_row_never_carries_utterance_text() -> None:
    observation = script.TurnObservation(
        scenario_id="social-x",
        turn_index=1,
        task_id="t-1",
        thread_id="thread-1",
        user_text="привет, меня зовут Гена",
        answer_text="Привет, Гена!",
        output=None,
        status="success",
        confidence=0.9,
        requires_review=False,
        state=script.TurnStateView(
            kind="social_conversation", continuation_kind=None, requires_review=False, budget_exhausted=None
        ),
        hops=None,
    )

    row = observation.whitelisted()

    assert row["kind"] == "social_conversation"
    assert not any("Гена" in str(value) for value in row.values())
