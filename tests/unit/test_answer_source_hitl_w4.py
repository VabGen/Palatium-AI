"""W4: clarify-source HITL + palatium_answer_source_total (ADR 0032 / SPEC-008)."""

from __future__ import annotations

from palatium_ai.application.services.routing_intent_resolver import resolve_routing_intent
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.agents.intent import IntentClassifierOutput
from palatium_ai.domain.hitl.source_choice import (
    SRCSEL_EDMS,
    SRCSEL_THREAD,
    SourceChoiceCardPolicy,
)
from palatium_ai.domain.policies.answer_source import AnswerSourceInputs, AnswerSourcePolicy
from palatium_ai.domain.policies.continuity import ContinuityPolicy
from palatium_ai.domain.types.axes import ANSWER_SOURCES


def _intent(**overrides: object) -> IntentClassifierOutput:
    payload: dict[str, object] = {
        "task_kind": "knowledge_request",
        "requires_mcp": False,
        "grounding": "optional",
        "confidence": 0.9,
        "reasoning": "w4",
    }
    payload.update(overrides)
    return IntentClassifierOutput(**payload)  # type: ignore[arg-type]


def test_needs_source_clarify_medium_corpus_with_uploads() -> None:
    decision = AnswerSourcePolicy.resolve(
        AnswerSourceInputs(
            user_text="найди документ с контрагентом 10 гор",
            has_thread_files=True,
            edms_capability_available=True,
        )
    )
    assert decision.source == "edms_corpus"
    assert AnswerSourcePolicy.needs_source_clarify(decision, has_thread_files=True) is True
    assert AnswerSourcePolicy.needs_source_clarify(decision, has_thread_files=False) is False


def test_explicit_sed_cue_skips_source_clarify() -> None:
    decision = AnswerSourcePolicy.resolve(
        AnswerSourceInputs(
            user_text="ищи в СЭД",
            has_thread_files=True,
        )
    )
    assert decision.source == "edms_corpus"
    assert AnswerSourcePolicy.needs_source_clarify(decision, has_thread_files=True) is False


def test_continuity_attributive_opens_source_clarify_not_thread_file() -> None:
    eff = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=_intent(),
        user_text="найди документ с контрагентом",
        has_thread_files=True,
    )
    assert eff.answer_source == "edms_corpus"
    assert eff.clarify_answer_source is True
    assert eff.requires_user_choice is True
    assert eff.underspecification_kind == "discrete_choice"
    assert eff.task_kind == "clarification_needed"
    assert eff.file_reference != "thread_file"


def test_hitl_srcsel_resume_binds_high_confidence() -> None:
    decision = AnswerSourcePolicy.resolve(
        AnswerSourceInputs(
            user_text="найди документ\n[selected_option action_id=srcsel_edms] В СЭД (Канцлер)",
            has_thread_files=True,
        )
    )
    assert decision.source == "edms_corpus"
    assert decision.reason == "hitl_source_choice"
    assert AnswerSourcePolicy.needs_source_clarify(decision, has_thread_files=True) is False


def test_source_choice_actions_include_thread_when_uploads() -> None:
    actions = SourceChoiceCardPolicy.build_actions(
        suggested="edms_corpus",
        has_thread_files=True,
    )
    ids = {a.action_id for a in actions}
    assert SRCSEL_EDMS in ids
    assert SRCSEL_THREAD in ids
    assert len(actions) >= 2
    assert SourceChoiceCardPolicy.is_source_choice(SRCSEL_EDMS) is True
    assert SourceChoiceCardPolicy.is_source_choice("filesel_1") is False


def test_record_answer_source_closed_labels() -> None:
    before = {src: agent_metrics.answer_source_count(src) for src in ANSWER_SOURCES}
    resolve_routing_intent(
        contextualizer=None,
        dialog=None,
        raw_intent=_intent(),
        user_text="ищи в СЭД",
        has_thread_files=False,
    )
    assert agent_metrics.answer_source_count("edms_corpus") == before["edms_corpus"] + 1
