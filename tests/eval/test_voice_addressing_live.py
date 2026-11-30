# tests/eval/test_voice_addressing_live.py

"""Live intent labels for the owner's addressing table (ADR 0020).

The behaviour ask used to be forced into ``identity_question`` — a fact read — so
«почему ты не обращаешься ко мне по имени?» got the bare name back. The predicate that
papered over it is deleted; the label now comes from the classifier prompt alone, with
`KNOWN FACTS` and `ADDRESS FORMALITY` in the writer's context.

This is an opt-in live check because the judgement is language understanding, not a
policy: the model must separate a *direct fact ask* («как меня зовут?») from a question
about the assistant's own behaviour («why don't you call me Gena?»), in both languages
and both registers. A deterministic predicate cannot prove that class of separation
without becoming the phrase list ADR 0020 removes.
"""

from __future__ import annotations

import pytest

from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.agents.intent_classifier import INTENT_CLASSIFIER_CONFIG, IntentClassifierAgent
from palatium_ai.application.orchestration.agent_bridge import intent_output_to_task_result, intent_to_agent_input
from palatium_ai.domain.agents.intent import IntentClassifierInput
from tests.eval.live_helpers import require_live

pytestmark = [pytest.mark.live, require_live]

#: Questions about the assistant's own behaviour or wording: language, not the stored fact.
_BEHAVIOUR_ASKS: tuple[str, ...] = (
    "почему ты не обращаешься ко мне по имени?",
    "Зачем ты спрашиваешь моё имя?",
    "А чего ты меня Геннадием не называешь?",
    "Why don't you call me Gena?",
    "Why is your name Claude?",
    "Почему мне нужно называть вам имя?",
    "Чому ти не звертаєшся до мене на ім'я?",
)

#: Direct asks about the user's stored fact: these must keep the fast fact-read path.
_FACT_ASKS: tuple[str, ...] = (
    "как меня зовут?",
    "как ко мне обращаться?",
)


async def _label(llm, text: str, *, index: int):
    harness = Harness(llm=llm)
    agent = IntentClassifierAgent(harness, INTENT_CLASSIFIER_CONFIG)
    task_input = IntentClassifierInput(
        task_id=f"voice-addressing-{index}",
        text=text,
        has_prior_dialog=True,
    )
    agent_input = intent_to_agent_input(task_input, trace_id="trace-eval", thread_id="thread-eval")
    output = await harness.execute_with_guardrails(agent, agent_input)
    return intent_output_to_task_result(
        output,
        task_id=task_input.task_id,
        agent_role=agent.config.role,
    )


@pytest.mark.parametrize("text", _BEHAVIOUR_ASKS)
@pytest.mark.asyncio()
async def test_a_behaviour_ask_is_never_the_fact_read(live_llm, text: str) -> None:
    result = await _label(live_llm, text, index=_BEHAVIOUR_ASKS.index(text))

    assert result.output is not None, f"classifier failed on: {text}"
    assert result.output.task_kind != "identity_question", (
        f"{text!r} took the stored-fact branch, which answers the name instead of the question"
    )


@pytest.mark.parametrize("text", _FACT_ASKS)
@pytest.mark.asyncio()
async def test_a_direct_fact_ask_stays_the_fact_read(live_llm, text: str) -> None:
    result = await _label(live_llm, text, index=100 + _FACT_ASKS.index(text))

    assert result.output is not None, f"classifier failed on: {text}"
    assert result.output.task_kind == "identity_question"
