# tests/contract/test_deterministic_repeat_contract.py

"""The repeat fuse's exemptions are a policy decision, never a call-site mood.

X3/S2: the same answer to the same ask must not leave the process twice, because that is the
turn failing to advance. Two cases are not a failure at all:

* a row that *reads stored state* (``identity_question``): «как меня зовут?» twice owes the
  same fact twice, and reporting a malfunction there would be a false admission;
* a social turn whose answer was rendered from our shipped copy because the budget ran out
  (``writer.renders_deterministic_social``): «привет» twice owes the same greeting twice, so
  «это сбой с моей стороны» is a false admission about a turn where nothing broke.

The second case cannot live in the table: ``social_conversation`` keeps a writer, because a
live social turn *is* composed (ADR 0020) and only the exhausted one falls back to the
template. The exemption is therefore a proven property of the turn (the same predicate the
budget renderer answers with), not the kind.

That distinction is a table plus one predicate, so these tests pin both:

* only writer-less rows may be exempt (a model rewording the same text twice is the defect);
* every writer-less row is listed somewhere in the matrix — a new deterministic row cannot
  inherit "not blamed" by accident;
* only a proven deterministic social turn is exempt; a composed one stays under the fuse;
* the exempt rows keep the truthful answer while still *measuring* the repeat.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from palatium_ai.application.orchestration.policy import (
    IDEMPOTENT_ANSWER_KINDS,
    PolicyViolationError,
    shipped_policy,
    validate_policy,
)
from palatium_ai.application.orchestration.writer import renders_deterministic_social
from palatium_ai.domain.attachments.context import AttachmentContextBlock, AttachmentTurnContext
from palatium_ai.domain.policies.continuity import EffectiveRoutingIntent
from palatium_ai.domain.policies.repeat import RepeatGuard

if TYPE_CHECKING:
    from palatium_ai.application.orchestration.state import AgentGraphState

_ASK = "как меня зовут?"
_ANSWER = "Тебя зовут Гена."


def _deterministic_rows() -> tuple[str, ...]:
    return tuple(sorted(kind for kind, row in shipped_policy().intents.items() if row.writer is None))


def test_every_deterministic_row_decides_its_repeat_semantics() -> None:
    """The matrix below is exhaustive over the table, so a new row must be placed by hand."""
    matrix = set(_deterministic_rows())
    assert set(IDEMPOTENT_ANSWER_KINDS) <= matrix, "an exempt row must be deterministic"
    assert matrix, "the table has no deterministic rows — the policy file is not loaded"


@pytest.mark.parametrize("kind", sorted(IDEMPOTENT_ANSWER_KINDS))
def test_an_exempt_row_keeps_the_truth_and_still_measures_the_repeat(kind: str) -> None:
    verdict = RepeatGuard.evaluate(
        answer_text=_ANSWER,
        user_text=_ASK,
        prior_turns=((_ASK, _ANSWER),),
        idempotent_state_answer=kind in IDEMPOTENT_ANSWER_KINDS,
    )

    assert verdict.blocked is False
    assert verdict.reason == "idempotent_state_answer"
    assert verdict.fingerprint.same_ask_repeats == 1, "dashboards must still see the repeat"


@pytest.mark.parametrize("kind", sorted(set(_deterministic_rows()) - IDEMPOTENT_ANSWER_KINDS))
def test_a_card_or_social_row_is_blocked_by_the_table(kind: str) -> None:
    """The table alone never exempts a card or a social row; only a proven render does.

    ``social_conversation`` stays on this side because it keeps a writer (a social turn with
    material is composed). The runner exempts only the deterministic social answer, proven by
    ``test_only_a_proven_deterministic_social_turn_is_exempt``.
    """
    verdict = RepeatGuard.evaluate(
        answer_text="Могу помочь так: разобрать документ.",
        user_text="привет",
        prior_turns=(("привет", "Могу помочь так: разобрать документ."),),
        idempotent_state_answer=kind in IDEMPOTENT_ANSWER_KINDS,
    )

    assert verdict.blocked is True
    assert verdict.reason == "identical_answer_same_ask"


def _routing_intent(**overrides: object) -> EffectiveRoutingIntent:
    fields: dict[str, object] = {
        "task_kind": "social_conversation",
        "requires_mcp": False,
        "grounding": "none",
        "reasoning": "phatic turn",
    }
    fields.update(overrides)
    return EffectiveRoutingIntent(**fields)  # type: ignore[arg-type]


def _social_state(**extra: object) -> AgentGraphState:
    state: dict[str, object] = {
        "task_id": "task-1",
        "thread_id": "thread-1",
        "user_text": "привет",
        "routing_intent": _routing_intent(),
    }
    state.update(extra)
    return state  # type: ignore[return-value]


def _attachment_context() -> AttachmentTurnContext:
    return AttachmentTurnContext(
        blocks=(
            AttachmentContextBlock(
                attachment_id=uuid4(),
                filename="contract.pdf",
                source="upload",
                fenced_text="текст",
                action="allow",
            ),
        )
    )


def test_only_a_proven_deterministic_social_turn_is_exempt() -> None:
    """The exemption follows the *rendered* answer, not the label (ADR 0020).

    A live social turn is composed by the writer, so it stays under the fuse. Only the
    turn whose budget ran out owes the shipped template — the same predicate the budget
    renderer answers with, so the fuse and the writer cannot disagree (050).
    """
    assert renders_deterministic_social(_social_state()) is False
    assert renders_deterministic_social(_social_state(budget_exhausted="calls")) is True
    assert (
        renders_deterministic_social(
            _social_state(budget_exhausted="calls", routing_intent=_routing_intent(task_kind="identity_question"))
        )
        is False
    )
    assert (
        renders_deterministic_social(
            _social_state(budget_exhausted="calls", routing_intent=_routing_intent(requires_user_choice=True))
        )
        is False
    )
    assert (
        renders_deterministic_social(_social_state(budget_exhausted="calls", attachment_context=_attachment_context())) is False
    )


def test_a_writable_row_cannot_be_exempted_at_startup() -> None:
    """Fail-closed at boot: the fuse must never stop reporting a composed repeat."""
    table = shipped_policy()
    kind = min(IDEMPOTENT_ANSWER_KINDS)
    poisoned = table.model_copy(
        update={
            "intents": {
                **table.intents,
                kind: table.intents[kind].model_copy(update={"writer": "formatter"}),
            }
        }
    )

    with pytest.raises(PolicyViolationError) as raised:
        validate_policy(poisoned)

    assert "idempotent answers" in str(raised.value)
