# tests/unit/test_attachment_sticky_thread_file_transform.py

"""Document-analysis expand keeps fence when file_reference=thread_file."""

from __future__ import annotations

from uuid import uuid4

from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow, attachment_ids_payload
from palatium_ai.domain.policies.attachment_stickiness import AttachmentStickinessPolicy


def test_expand_over_thread_file_rehydrates_instead_of_clearing() -> None:
    doc_id = uuid4()
    window = DialogTurnWindow(
        thread_id="t1",
        turns=(
            DialogTurn(
                thread_id="t1",
                role="user",
                content="вот договор",
                payload=attachment_ids_payload((doc_id,)),
                seq=0,
            ),
            DialogTurn(
                thread_id="t1",
                role="assistant",
                content="Факты: сумма 5000 BYN.",
                seq=1,
            ),
        ),
    )
    decision = AttachmentStickinessPolicy.decide_rehydrate(
        continuation_kind="format",
        refers_to_prior=True,
        has_turn_attachments=False,
        dialog=window,
        prior_context="Факты: сумма 5000 BYN.",
        trust_prior_for_workers=True,
        transformation="expand",
        file_reference="thread_file",
    )
    assert decision.clear_pending is False
    assert decision.attachment_ids == (doc_id,)
    assert decision.reason == "rehydrate_prior_attachments"
