"""Social turns with an open thread are prior-bound for the Formatter transcript."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import cast
from uuid import uuid4

from palatium_ai.application.orchestration.selectors import resolved_refers_to_prior
from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from palatium_ai.domain.policies.continuity import EffectiveRoutingIntent


def test_social_with_assistant_prior_is_refers_to_prior() -> None:
    window = DialogTurnWindow(
        thread_id="t1",
        turns=(
            DialogTurn(
                id=uuid4(),
                thread_id="t1",
                role="user",
                content="давай продолжим",
                seq=0,
                created_at=datetime.now(UTC),
            ),
            DialogTurn(
                id=uuid4(),
                thread_id="t1",
                role="assistant",
                content="Ход принят.",
                seq=1,
                created_at=datetime.now(UTC),
            ),
        ),
        limit=12,
    )
    intent = EffectiveRoutingIntent(
        task_kind="social_conversation",
        requires_mcp=False,
        requires_user_choice=False,
        underspecification_kind="none",
        candidate_capabilities=(),
        grounding="none",
        grounding_reason="",
        transformation="none",
        response_shape="prose",
        file_reference="none",
        identity_ask_axis="none",
        continuation_kind="new_topic",
        prior_context=None,
        suppress_intent_hitl=False,
        trust_prior_for_workers=False,
        reasoning="social spoken turn",
    )
    state = cast(
        "AgentGraphState",
        {"routing_intent": intent, "dialog_window": window, "contextualization": None},
    )
    assert resolved_refers_to_prior(state) is True


def test_social_without_assistant_prior_is_not_forced() -> None:
    window = DialogTurnWindow(
        thread_id="t1",
        turns=(
            DialogTurn(
                id=uuid4(),
                thread_id="t1",
                role="user",
                content="привет",
                seq=0,
                created_at=datetime.now(UTC),
            ),
        ),
        limit=12,
    )
    intent = EffectiveRoutingIntent(
        task_kind="social_conversation",
        requires_mcp=False,
        requires_user_choice=False,
        underspecification_kind="none",
        candidate_capabilities=(),
        grounding="none",
        grounding_reason="",
        transformation="none",
        response_shape="prose",
        file_reference="none",
        identity_ask_axis="none",
        continuation_kind="new_topic",
        prior_context=None,
        suppress_intent_hitl=False,
        trust_prior_for_workers=False,
        reasoning="opening greeting",
    )
    state = cast(
        "AgentGraphState",
        {"routing_intent": intent, "dialog_window": window, "contextualization": None},
    )
    assert resolved_refers_to_prior(state) is False
