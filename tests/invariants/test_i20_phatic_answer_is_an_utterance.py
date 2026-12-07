"""I20 — a phatic turn is answered by a short utterance, never by a report about our machinery.

Constitution: a user must never see the assistant's analysis of its own payload or
context assembly. Live leak (2026-11-20): «привет» → «Ситуация / РЕКОМЕНДАЦИИ», a headed
report explaining that the name lived in ``user_facts`` but not in ``<formatter_input>``.

ADR 0020 re-ratified *how* the utterance is produced, not whether it must be one: a live
social turn is composed by the writer, because the greeting and a question about the
assistant's own behaviour are language. ADR 0028 retires the canned greeting on the two
emergency paths — budget exhaustion and a meta-leak tripwire — so those seams now owe an
honest exit / keep+review, never «Я на связи.» The invariant is measured at four seams.

| Seam | Production point | Mutation that must turn this module red |
|---|---|---|
| model path | ``nodes._terminal_formatter_result`` | add a social short-circuit back → red |
| output guard | ``nodes._gate_meta_answer`` | stop calling it after the model result → red |
| shape rule | ``MetaAnswerPolicy.evaluate`` | drop the chrome check → red |
| exhausted exit | ``writer.render_budget_exhausted`` | reintroduce a canned greeting → red |
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from palatium_ai.application.agents.formatter.parsing import build_formatter_user_payload
from palatium_ai.application.orchestration import nodes, writer
from palatium_ai.application.orchestration.node_inputs import build_formatter_input
from palatium_ai.application.orchestration.snapshot import OrchestrationSnapshot
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.agents.intent import IntentClassifierOutput, IntentTaskResult
from palatium_ai.domain.attachments.context import AttachmentContextBlock, AttachmentTurnContext
from palatium_ai.domain.content import (
    CalloutBlock,
    ContentDocument,
    DocumentMeta,
    HeadingBlock,
    ParagraphBlock,
)
from palatium_ai.domain.memory.profile_facts import ProfileFact, ProfileProjection
from palatium_ai.domain.memory.tool_output import wrap_untrusted_tool_output
from palatium_ai.domain.policies.continuity import EffectiveRoutingIntent
from palatium_ai.domain.policies.meta_answer import MetaAnswerPolicy


def _intent() -> EffectiveRoutingIntent:
    return EffectiveRoutingIntent(
        task_kind="social_conversation",
        requires_mcp=False,
        grounding="none",
        grounding_reason="phatic",
        reasoning="phatic greeting",
    )


def _state(**extra: Any) -> dict[str, Any]:
    state: dict[str, Any] = {
        "task_id": "task-1",
        "thread_id": "thread-1",
        "user_text": "привет",
        "response_locale": "ru-RU",
        "routing_intent": _intent(),
    }
    state.update(extra)
    return state


def _agent() -> SimpleNamespace:
    return SimpleNamespace(config=SimpleNamespace(role="formatter"))


def _extracted_attachment() -> AttachmentContextBlock:
    return AttachmentContextBlock(
        attachment_id=uuid4(),
        filename="contract.pdf",
        source="attachment:contract.pdf",
        fenced_text=wrap_untrusted_tool_output("Условия договора.", source="attachment:contract.pdf"),
        action="allow",
        mime_type="application/pdf",
        text_state="extracted",
    )


def _drifted_report() -> ContentDocument:
    """The live leak, as a document the Formatter could have produced."""
    return ContentDocument(
        locale="ru",
        title="Ситуация",
        blocks=(
            HeadingBlock(level=2, text="Ситуация"),
            ParagraphBlock(
                text=(
                    "Пользователь ожидает, что вы запомнили его имя из предыдущих сообщений. "
                    "Однако в текущем контексте диалога информация о его имени отсутствует."
                )
            ),
            CalloutBlock(tone="warning", body="Техническое решение: используйте внешнюю память."),
        ),
        meta=DocumentMeta(confidence=0.9),
    )


def _verified_profile(name: str) -> ProfileProjection:
    return ProfileProjection(
        user_id="user-1",
        facts=(
            ProfileFact(
                entry_key="profile-name",
                slot="user.preferred_name",
                kind="fact",
                text=f"Имя: {name}",
                value=name,
                user_id="user-1",
                origin="user_hitl",
                trust="verified",
            ),
        ),
    )


@pytest.mark.asyncio()
async def test_a_live_social_turn_reaches_the_writer_not_a_short_circuit() -> None:
    """ADR 0020: the greeting is composed, so the node must not replace it with a template.

    The seam is ``_terminal_formatter_result``: a social turn that has not exhausted its
    budget returns ``None`` here and continues to the Formatter LLM. Adding the old
    deterministic branch back turns this test red.
    """
    assert await nodes._terminal_formatter_result(_state()) is None  # type: ignore[arg-type]


def test_a_budget_exhausted_social_turn_exits_honestly_not_with_a_greeting() -> None:
    """Alive 2026-12-01: exhausted social owes an honest exit, never «Я на связи.» / a name greeting."""
    state = {**_state(), "budget_exhausted": "calls"}
    result = writer.render_budget_exhausted(state, profile=_verified_profile("Анна"))  # type: ignore[arg-type]

    assert result is not None
    assert result.output is not None
    text = result.output.plain_text()
    assert text.strip(), "I20: the exhausted turn still owes an answer"
    assert "лимит" in text.lower()
    assert "Я на связи." not in text
    assert "Анна" not in text, "a canned greeting must not steal the exhausted social turn"
    assert MetaAnswerPolicy.evaluate(task_kind="social_conversation", document=result.output).leaked is False


@pytest.mark.asyncio()
async def test_a_report_on_a_greeting_is_kept_under_review_not_swapped(monkeypatch: pytest.MonkeyPatch) -> None:
    """I20 tripwire stays; repair is keep+review, never a canned greeting (ADR 0020)."""
    drifted = FormatterTaskResult(
        task_id="task-1",
        agent_role="formatter",
        status="success",
        confidence=0.9,
        output=_drifted_report(),
    )

    async def _cached(**_kwargs: object) -> FormatterTaskResult:
        return drifted

    monkeypatch.setattr(
        "palatium_ai.application.services.turn_response_cache.try_cached_formatter_result",
        _cached,
    )
    harness = MagicMock()
    state = _state(attachment_context=AttachmentTurnContext(blocks=(_extracted_attachment(),)))

    with (
        patch.object(nodes, "OrchestrationSnapshot") as snapshot,
        patch(
            "palatium_ai.application.orchestration.node_inputs.build_formatter_input",
            return_value=MagicMock(task_id="task-1"),
        ),
    ):
        snapshot.from_state.return_value = MagicMock()
        update = await nodes.formatter_node(state, _agent(), harness)  # type: ignore[arg-type]

    result = update["formatted"]
    assert result is not None
    assert result.output is not None
    assert result.output.title is None
    assert result.requires_review is True
    assert "Я на связи." not in result.output.plain_text()
    assert "formatter_input" not in result.output.plain_text()


def test_social_greeting_template_is_retired() -> None:
    """Product voice is composed; the greeting symbol fails closed to None (I11)."""
    assert writer.render_social_greeting(_state(), profile=_verified_profile("Анна")) is None  # type: ignore[arg-type]


def test_chrome_on_a_phatic_turn_is_a_leak_by_shape() -> None:
    verdict = MetaAnswerPolicy.evaluate(
        task_kind="social_conversation",
        document=_drifted_report(),
    )

    assert verdict.leaked is True
    # The report's title is its first piece of document chrome; the heading and the
    # callout are covered by ``tests/unit/test_meta_answer_policy.py``.
    assert verdict.reason == "title_on_utterance"


@pytest.mark.asyncio()
async def test_a_continuation_mislabelled_social_keeps_its_answer() -> None:
    """Shape is not proof of meta talk: a follow-up's real answer must survive the gate.

    Live 2026-11-25: the classifier clipped a follow-up to ``social_conversation``, the
    writer streamed a substantive answer, and the gate replaced it with the greeting —
    the user saw a one-line off-topic template. A ``continuation_kind`` other than
    ``new_topic`` is typed proof the turn answers the dialog; the gate still protects a
    new-topic greeting (the test above).
    """
    intent = _intent().model_copy(update={"continuation_kind": "answer"})
    result = FormatterTaskResult(
        task_id="task-1",
        agent_role="formatter",
        status="success",
        confidence=0.9,
        output=_drifted_report(),
    )

    gated = await nodes._gate_meta_answer(result, _state(routing_intent=intent))

    assert gated is result, "a real answer must not be swapped for the greeting"


@pytest.mark.asyncio()
async def test_a_substantive_revision_after_prior_keeps_its_answer() -> None:
    """Live 2026-12-01: «я просил тезисный анализ» after a document answer → not «Я на связи.»."""
    intent = _intent().model_copy(
        update={
            "continuation_kind": "new_topic",
            "prior_context": "Паспорт договора\nТип: Договор оказания услуг.",
        }
    )
    result = FormatterTaskResult(
        task_id="task-1",
        agent_role="formatter",
        status="success",
        confidence=0.9,
        output=_drifted_report(),
    )
    state = _state(routing_intent=intent, user_text="я просил тезисный анализ")

    gated = await nodes._gate_meta_answer(result, state)

    assert gated is result, "a revision of a document answer must not become the greeting template"


def test_the_formatter_prompt_does_not_ask_for_prose_from_an_empty_field() -> None:
    """The instruction the model followed: «final_text is empty → synthesize briefly».

    A prompt is not a gate (020), but a prompt that *asks* for invented prose is a
    landmine on every future path that reaches the model without material.
    """
    from palatium_ai.application.agents.formatter.prompts import (
        FORMATTER_SCHEMA_PROMPT,
        FORMATTER_SYSTEM_PROMPT,
    )

    for prompt in (FORMATTER_SYSTEM_PROMPT, FORMATTER_SCHEMA_PROMPT):
        lowered = prompt.lower()
        assert "synthesize briefly" not in lowered
        assert "compose a reply (final_text is" not in lowered


def test_the_thread_fact_reaches_the_writer_payload() -> None:
    """`phatic_opening` is state, not a guess: state → FormatterInput → payload.

    The check for "this turn re-opened the thread" reads the same value back from the
    checkpoint, so a broken wire here would make the gate green for the wrong reason.
    """
    snapshot = OrchestrationSnapshot.from_state(_thread_fact_state())  # type: ignore[arg-type]

    task_input = build_formatter_input(snapshot, _thread_fact_state())  # type: ignore[arg-type]

    assert task_input.phatic_opening == "prior"
    assert build_formatter_user_payload(task_input)["phatic_opening"] == "prior"


def test_the_thread_fact_survives_the_agent_bridge_wire() -> None:
    """The fact used to die between the graph and the agent: both hops are pinned.

    ``formatter_to_agent_input`` serialises the whitelisted context and
    ``decode_formatter_input`` rebuilds the typed input; either one forgetting the key made
    the prompt claim «opening» on an open thread.
    """
    from palatium_ai.application.agents.formatter.parsing import decode_formatter_input
    from palatium_ai.application.orchestration.agent_bridge import formatter_to_agent_input

    task_input = build_formatter_input(  # type: ignore[arg-type]
        OrchestrationSnapshot.from_state(_thread_fact_state()),  # type: ignore[arg-type]
        _thread_fact_state(),  # type: ignore[arg-type]
    )
    agent_input = formatter_to_agent_input(task_input, trace_id="trace-1", thread_id="thread-1")

    decoded = decode_formatter_input({**agent_input.context, "_task_id": task_input.task_id})

    assert decoded.phatic_opening == "prior"
    assert decode_formatter_input({**agent_input.context, "phatic_opening": "", "_task_id": "t1"}).phatic_opening is None


def _thread_fact_state() -> dict[str, Any]:
    return {
        **_state(),
        "phatic_opening": "prior",
        "classification": IntentTaskResult(
            task_id="task-1",
            agent_role="intent_classifier",
            status="success",
            confidence=0.9,
            requires_review=False,
            output=IntentClassifierOutput(
                task_kind="social_conversation",
                requires_mcp=False,
                confidence=0.9,
                reasoning="phatic",
            ),
        ),
    }
