"""Identity formulations must never sticky-fence a thread file."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from palatium_ai.domain.agents.intent import IntentClassifierOutput
from palatium_ai.domain.memory.contextualizer import ContextualizerOutput
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow, attachment_ids_payload
from palatium_ai.domain.policies.attachment_stickiness import AttachmentStickinessPolicy
from palatium_ai.domain.policies.continuity import ContinuityPolicy

_ASKS = (
    "что ты знаешь обо мне",
    "что ты знаешь обо мне?",
    "расскажи что знаешь про меня",
    "who am I to you",
    "что ты помнишь обо мне",
)


def _file_window() -> DialogTurnWindow:
    doc_id = uuid4()
    return DialogTurnWindow(
        thread_id="th-id",
        turns=(
            DialogTurn(
                id=uuid4(),
                thread_id="th-id",
                role="user",
                content="разбери договор",
                payload=attachment_ids_payload((doc_id,), attachment_names=("Договор.docx",)),
                seq=0,
                created_at=datetime.now(UTC),
            ),
            DialogTurn(
                id=uuid4(),
                thread_id="th-id",
                role="assistant",
                content="Раздел 5: Скан 1 …",
                seq=1,
                created_at=datetime.now(UTC),
            ),
        ),
        limit=12,
    )


@pytest.mark.parametrize("ask", _ASKS)
def test_identity_formulations_never_promote_thread_file(ask: str) -> None:
    window = _file_window()
    raw = IntentClassifierOutput(
        task_kind="identity_question",
        requires_mcp=False,
        identity_ask_axis="none",
        grounding="none",
        candidate_capabilities=(),
        confidence=0.92,
        reasoning="about me",
    )
    ctx = ContextualizerOutput(
        rewritten_query=ask,
        continuation_kind="answer",
        confidence=0.9,
        refers_to_prior=True,
        prior_assistant_excerpt="Раздел 5: Скан 1 …",
        reasoning="false prior bind",
    )
    effective = ContinuityPolicy.resolve(
        contextualizer=ctx,
        dialog=window,
        raw_intent=raw,
        user_text=ask,
        has_thread_files=True,
        has_turn_attachments=False,
    )
    assert effective.file_reference != "thread_file"
    sticky = AttachmentStickinessPolicy.decide_rehydrate(
        continuation_kind=effective.continuation_kind,
        refers_to_prior=effective.trust_prior_for_workers,
        has_turn_attachments=False,
        dialog=window,
        prior_context=effective.prior_context,
        trust_prior_for_workers=effective.trust_prior_for_workers,
        file_reference=effective.file_reference,
        user_text=ask,
    )
    assert sticky.attachment_ids == ()
