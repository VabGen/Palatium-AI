"""W2: Continuity emits answer_source; thread_file only for thread_attachments."""

from __future__ import annotations

from datetime import UTC, datetime

from palatium_ai.domain.agents.intent import IntentClassifierOutput
from palatium_ai.domain.memory.contextualizer import ContextualizerOutput
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from palatium_ai.domain.policies.continuity import ContinuityPolicy

_NOW = datetime(2026, 12, 3, 19, 30, tzinfo=UTC)


def _intent(**overrides: object) -> IntentClassifierOutput:
    payload: dict[str, object] = {
        "task_kind": "knowledge_request",
        "requires_mcp": True,
        "grounding": "optional",
        "confidence": 0.9,
        "reasoning": "w2",
    }
    payload.update(overrides)
    return IntentClassifierOutput(**payload)  # type: ignore[arg-type]


def test_s1_attributive_edms_no_thread_file() -> None:
    eff = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=_intent(),
        user_text="найди документ с контрагентом 10 гор",
        has_thread_files=True,
        thread_file_named=False,
    )
    assert eff.answer_source == "edms_corpus"
    assert eff.file_reference != "thread_file"
    # W4: medium attributive + uploads → source card, not Select files.
    assert eff.clarify_answer_source is True
    assert eff.requires_user_choice is True
    assert eff.task_kind == "clarification_needed"


def test_s2_sed_cue_clears_named_thread() -> None:
    window = DialogTurnWindow(
        thread_id="t1",
        turns=(
            DialogTurn(
                thread_id="t1",
                role="user",
                content="найди документ с контрагентом",
                seq=0,
                created_at=_NOW,
            ),
            DialogTurn(
                thread_id="t1",
                role="assistant",
                content="Файл не найден",
                seq=1,
                created_at=_NOW,
            ),
        ),
        limit=12,
    )
    ctx = ContextualizerOutput(
        rewritten_query="ищи в СЭД",
        continuation_kind="answer",
        refers_to_prior=True,
        confidence=0.9,
        reasoning="corr",
    )
    eff = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=window,
        raw_intent=_intent(file_reference="thread_file"),
        user_text="ищи в СЭД",
        has_thread_files=True,
        thread_file_named=True,
    )
    assert eff.answer_source == "edms_corpus"
    assert eff.file_reference != "thread_file"
    # Explicit high-confidence СЭД cue never asks source (W4).
    assert eff.clarify_answer_source is False


def test_s4_named_local_miss_keeps_thread() -> None:
    eff = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=_intent(),
        user_text="перечитай файл заявление",
        has_thread_files=True,
        thread_file_named=True,
    )
    assert eff.answer_source == "thread_attachments"
    assert eff.file_reference == "thread_file"


def test_s6_identity_memory_facts() -> None:
    eff = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=_intent(task_kind="identity_question", requires_mcp=False, grounding="none"),
        user_text="что ты знаешь обо мне",
        has_thread_files=True,
    )
    assert eff.answer_source == "memory_facts"
    assert eff.file_reference != "thread_file"


def test_s7_dialog_meta_transcript() -> None:
    window = DialogTurnWindow(
        thread_id="t1",
        turns=(
            DialogTurn(thread_id="t1", role="user", content="сравни файлы", seq=0, created_at=_NOW),
            DialogTurn(thread_id="t1", role="assistant", content="Сравнение", seq=1, created_at=_NOW),
        ),
        limit=12,
    )
    ctx = ContextualizerOutput(
        rewritten_query="о чем я тебя спрашивал?",
        continuation_kind="answer",
        refers_to_prior=True,
        confidence=0.9,
        reasoning="meta",
    )
    eff = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=window,
        raw_intent=_intent(task_kind="social_conversation", requires_mcp=False, grounding="none"),
        user_text="о чем я тебя спрашивал?",
        has_thread_files=True,
        thread_file_named=False,
    )
    assert eff.answer_source == "dialog_transcript"
    assert eff.file_reference != "thread_file"


def test_s9_scope_all_is_thread() -> None:
    eff = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=None,
        raw_intent=_intent(attachment_scope="all", file_reference="thread_file"),
        user_text="сравни файлы",
        has_thread_files=True,
    )
    assert eff.answer_source == "thread_attachments"
    assert eff.file_reference == "thread_file"
