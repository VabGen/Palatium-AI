"""Dialog-meta: extractive user asks, Continuity clears file fence."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from palatium_ai.domain.agents.intent import IntentClassifierOutput
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow, attachment_ids_payload
from palatium_ai.domain.policies.attachment_stickiness import AttachmentStickinessPolicy
from palatium_ai.domain.policies.continuity import ContinuityPolicy
from palatium_ai.domain.policies.dialog_meta import DialogMetaPolicy


def _window(*asks: str) -> DialogTurnWindow:
    turns: list[DialogTurn] = []
    seq = 0
    for ask in asks:
        turns.append(
            DialogTurn(
                id=uuid4(),
                thread_id="th-meta",
                role="user",
                content=ask,
                seq=seq,
                created_at=datetime.now(UTC),
            )
        )
        seq += 1
        turns.append(
            DialogTurn(
                id=uuid4(),
                thread_id="th-meta",
                role="assistant",
                content="ok",
                seq=seq,
                created_at=datetime.now(UTC),
            )
        )
        seq += 1
    return DialogTurnWindow(thread_id="th-meta", turns=tuple(turns), limit=24)


def test_dialog_meta_detection_and_extractive_list() -> None:
    assert DialogMetaPolicy.is_dialog_meta_ask("о чем я тебя спрашивал?")
    assert DialogMetaPolicy.is_dialog_meta_ask("о чём я тебя спрашивал")
    assert not DialogMetaPolicy.is_dialog_meta_ask("сравни файлы договор")
    window = _window("сравни договоры", "какой основной долг", "подготовь проект ответа")
    text = DialogMetaPolicy.extractive_answer(window)
    assert "сравни договоры" in text
    assert "какой основной долг" in text
    assert "подготовь проект ответа" in text
    assert "Раздел 5" not in text


def test_continuity_dialog_meta_clears_file_fence() -> None:
    doc_id = uuid4()
    window = DialogTurnWindow(
        thread_id="th-meta",
        turns=(
            DialogTurn(
                id=uuid4(),
                thread_id="th-meta",
                role="user",
                content="сравни файлы",
                payload=attachment_ids_payload((doc_id,), attachment_names=("Договор.docx",)),
                seq=0,
                created_at=datetime.now(UTC),
            ),
            DialogTurn(
                id=uuid4(),
                thread_id="th-meta",
                role="assistant",
                content="Сравнение готово",
                seq=1,
                created_at=datetime.now(UTC),
            ),
        ),
        limit=12,
    )
    raw = IntentClassifierOutput(
        task_kind="knowledge_request",
        requires_mcp=True,
        file_reference="thread_file",
        grounding="required",
        candidate_capabilities=("retrieve",),
        confidence=0.9,
        reasoning="mislabeled meta as knowledge",
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=None,
        dialog=window,
        raw_intent=raw,
        user_text="о чем я тебя спрашивал?",
        has_thread_files=True,
    )
    assert effective.dialog_meta_overview is True
    assert effective.file_reference != "thread_file"
    assert effective.grounding == "none"
    assert effective.continuation_kind == "new_topic"
    sticky = AttachmentStickinessPolicy.decide_rehydrate(
        continuation_kind=effective.continuation_kind,
        refers_to_prior=False,
        has_turn_attachments=False,
        dialog=window,
        prior_context=None,
        trust_prior_for_workers=False,
        file_reference=effective.file_reference,
        user_text="о чем я тебя спрашивал?",
    )
    assert sticky.attachment_ids == ()
