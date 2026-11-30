"""SPEC-002 contract: the grounding mode cannot switch the re-read off.

``test_i6_*`` scans the source for the deleted reason string. A source scan alone can be
satisfied by renaming the branch, so this file pins the *shape* of the decision: the
grounding axis is not a parameter any more, and a ``required`` turn binds the upload it
continues exactly like an ``optional`` one.
"""

from __future__ import annotations

import inspect

from uuid import uuid4

from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow, attachment_ids_payload
from palatium_ai.domain.policies.attachment_stickiness import AttachmentStickinessPolicy


def test_grounding_is_not_an_input_of_the_rehydrate_decision() -> None:
    parameters = inspect.signature(AttachmentStickinessPolicy.decide_rehydrate).parameters

    assert "grounding" not in parameters
    assert "adaptive_grounding_enabled" not in parameters


def test_required_grounding_binds_the_continued_upload() -> None:
    """The turn that needs the document's text is the one that must get it (I6)."""
    attachment_id = uuid4()
    window = DialogTurnWindow(
        thread_id="t1",
        turns=(
            DialogTurn(
                thread_id="t1",
                role="user",
                content="вот заявка",
                payload=attachment_ids_payload((attachment_id,)),
                seq=0,
            ),
            DialogTurn(thread_id="t1", role="assistant", content="Заявка описывает сведения СЭД", seq=1),
        ),
    )

    decision = AttachmentStickinessPolicy.decide_rehydrate(
        continuation_kind="answer",
        refers_to_prior=True,
        has_turn_attachments=False,
        dialog=window,
        prior_context="Заявка описывает сведения СЭД",
        trust_prior_for_workers=True,
    )

    assert decision.attachment_ids == (attachment_id,)
    assert decision.rehydrate_source == "message_binding"
    assert decision.reason == "rehydrate_prior_attachments"


def test_no_sticky_binding_is_invented_when_the_prior_names_nothing() -> None:
    """Deleting the skip branch must not become "bind the newest upload" (wrong-file echo).

    Two thread files make the single-file fallback inapplicable, so a needle that matches
    no turn must bind nothing at all.
    """
    first = uuid4()
    second = uuid4()
    window = DialogTurnWindow(
        thread_id="t1",
        turns=(
            DialogTurn(
                thread_id="t1",
                role="user",
                content="вот заявка",
                payload=attachment_ids_payload((first,)),
                seq=0,
            ),
            DialogTurn(thread_id="t1", role="assistant", content="Сведения СЭД", seq=1),
            DialogTurn(
                thread_id="t1",
                role="user",
                content="вот скан",
                payload=attachment_ids_payload((second,)),
                seq=2,
            ),
            DialogTurn(thread_id="t1", role="assistant", content="Скан прочитан", seq=3),
        ),
    )

    decision = AttachmentStickinessPolicy.decide_rehydrate(
        continuation_kind="answer",
        refers_to_prior=True,
        has_turn_attachments=False,
        dialog=window,
        prior_context="совсем другой текст без совпадений",
        trust_prior_for_workers=True,
    )

    assert decision.attachment_ids == ()
    assert decision.rehydrate_source == "none"
    assert decision.reason == "no_dialog_attachment_refs"
