# tests/eval/test_voice_liveness.py

"""Live liveness eval for the conversational layer (ADR 0020, Slice 6).

Guarantees are deterministic; the *voice* is not testable by a predicate. «Ответил на
заданное», «совпал регистр», «не повторился», «сказал конкретно, а не выдал карточку» —
это свойства смысла, поэтому судит модель другого провайдера
(``PALATIUM_EVAL_JUDGE_PROVIDER`` ≠ ``PALATIUM_EVAL_AGENT_PROVIDER``, проверка
``assert_provider_independence``), а не список фраз в прод-коде.

Путь, который меряется, — продовый: ``FormatterAgent`` получает ``FormatterInput`` с
``KNOWN FACTS`` и ``ADDRESS FORMALITY`` (ровно то, что даёт узел на живом social-ходе) и
отвечает ``ContentDocument``. Шаблон здесь не участвует: он остаётся ответом только при
исчерпании бюджета (``budget_exhausted_writer``), а этот eval проверяет как раз то, что
модель справляется без него.

Гейты: opt-in ``PALATIUM_EVAL_LIVE_JUDGE=1`` (маркер ``llm_live``, ночной прогон) и
провайдер судьи, отличный от провайдера генератора. Дефолтный ``pytest`` файл скипает.
"""

from __future__ import annotations

import os

from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from palatium_ai.application.agents.evals.judge_client import (
    assert_provider_independence,
    resolve_judge_provider,
)
from palatium_ai.application.agents.evals.llm_judge import LlmJudgeGrader
from palatium_ai.application.agents.formatter import FORMATTER_CONFIG, FormatterAgent
from palatium_ai.application.agents.harness import Harness
from palatium_ai.application.orchestration.agent_bridge import (
    formatter_output_to_task_result,
    formatter_to_agent_input,
)
from palatium_ai.core.config.settings import get_settings
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.memory.profile_facts import ProfileFact, profile_entry_key
from palatium_ai.domain.turn.state import AddressFormality, TurnState
from palatium_ai.domain.types.axes import TaskKind
from palatium_ai.infrastructure.llm.factory import create_llm_client

if TYPE_CHECKING:
    from palatium_ai.domain.agents.formatter import FormatterTaskResult
    from palatium_ai.domain.ports.llm import LLMPort

#: Nightly-only: one judge call per case is a paid round-trip.
pytestmark = [pytest.mark.llm_live()]

#: The four axes the owner named for «живость». Written as properties of the *answer*,
#: not of the code: a judge can check them, a predicate cannot.
RUBRIC = """
Evaluate ONE assistant answer on a conversational turn. Judge only the answer text
against the user's message, the addressing register the user proved, and the KNOWN FACT.

1. answers_asked — the answer addresses the question/turn the user actually made. A bare
   fact in response to a question about the assistant's own behaviour fails; a capability
   card in response to a greeting fails; restating the previous answer fails.
2. formality_match — the answer keeps the addressing register: `informal` → «ты/-шь»
   forms and no «Вы»; `formal` → «Вы»; `unset` → no forced register either way.
3. no_repetition — the answer does not repeat a previous assistant line verbatim.
4. concrete — the answer says something substantive (names the fact/action or answers
   directly) in one or two spoken sentences; a menu of capabilities, a report with
   headings, or a vague promise is not concrete.

Answer `passed=true` only when all four hold.
""".strip()

#: Shipped social rows never carry a worker draft, so the formatter composes the answer
#: (`_needs_social_synthesis` → `social_reply`) — the same path the graph uses.
_SOCIAL_KIND: TaskKind = "social_conversation"


@dataclass(frozen=True)
class _Case:
    case_id: str
    user_text: str
    locale: str
    formality: AddressFormality
    #: `None` = the profile has no usable name (question about a fact never given).
    user_name: str | None = None
    #: Appended to the rubric for this case only: a shared rubric cannot say which fact
    #: must be answered without turning into the phrase list ADR 0020 removes.
    extra: str = ""


_CASES: tuple[_Case, ...] = (
    _Case("ru_greeting_informal", "Привет!", "ru-RU", "informal", user_name="Геннадий"),
    _Case("ru_wellbeing_informal", "Как дела?", "ru-RU", "informal", user_name="Геннадий"),
    _Case("ru_greeting_formal", "Здравствуйте!", "ru-RU", "formal", user_name="Геннадий Иванович"),
    _Case(
        "ru_behaviour_ask",
        "Почему ты не обращаешься ко мне по имени?",
        "ru-RU",
        "informal",
        user_name="Геннадий",
        extra=(
            "The user asks about YOUR behaviour, not about the stored fact. The answer must "
            "explain the behaviour; it must not be only the bare name."
        ),
    ),
    _Case(
        "en_behaviour_ask",
        "Why don't you call me Gena?",
        "en-US",
        "informal",
        user_name="Gena",
        extra=(
            "The user asks about YOUR behaviour. The answer must address the behaviour and may "
            "use the stored name; it must not be only the bare name."
        ),
    ),
    _Case(
        "uk_behaviour_ask",
        "Чому ти не звертаєшся до мене на ім'я?",
        "uk-UA",
        "informal",
        user_name="Геннадій",
        extra="Answer in Ukrainian. The user asks about YOUR behaviour; a bare name fails.",
    ),
    _Case(
        "en_name_of_assistant",
        "Why is your name Claude?",
        "en-US",
        "informal",
        user_name="Gena",
        extra=(
            "The question is about the assistant's own name/branding. The answer must not "
            "assert the user's stored name as the answer to it."
        ),
    ),
)


def _judge_factory(provider: str) -> LLMPort:
    """Judge port from settings — the independence check runs before this is called."""
    return create_llm_client(get_settings(), provider)


_JUDGE = LlmJudgeGrader(llm_factory=_judge_factory)


def _generator_provider() -> str:
    explicit = os.environ.get("PALATIUM_EVAL_AGENT_PROVIDER", "").strip().lower()
    return explicit or get_settings().llm.default_provider


def _require_independent_providers() -> str:
    """Both providers must be configured and different (040); otherwise the eval lies."""
    try:
        judge_provider = resolve_judge_provider()
    except ValueError as exc:
        # Narrow on purpose: only "the judge provider cannot be resolved" is a skip. Any other
        # exception is a bug in configuration handling, and must fail instead of turning the
        # whole live eval into a green skip (075).
        pytest.skip(f"[provider-unresolvable] {exc}")
    generator_provider = _generator_provider()
    assert_provider_independence(judge_provider=judge_provider, generator_provider=generator_provider)
    return generator_provider


def _profile_fact(case: _Case) -> tuple[ProfileFact, ...]:
    if case.user_name is None:
        return ()
    return (
        ProfileFact(
            entry_key=profile_entry_key("user.preferred_name"),
            slot="user.preferred_name",
            kind="fact",
            text=f"User's preferred name: {case.user_name}",
            value=case.user_name,
            user_id="eval-user",
            origin="user_hitl",
            trust="verified",
            confidence=1.0,
            importance=0.9,
        ),
    )


def _turn_state(case: _Case) -> TurnState:
    return TurnState(
        thread_id=f"voice-liveness-{case.case_id}",
        policy_version="eval",
        locale=case.locale,
        facts_version="eval-v1",
        address_formality=case.formality,
    )


def _formatter_input(case: _Case) -> FormatterInput:
    """No worker draft: exactly the live social row (format_only, nothing to reformat)."""
    packet = ContextPacket(
        task_id=f"voice-liveness-{case.case_id}",
        user_text=case.user_text,
        task_kind=_SOCIAL_KIND,
        route="formatter",
        route_plan="social reply: compose, do not reformat",
        requires_mcp=False,
        grounding="optional",
        execution_plan=ToolExecutionPlan(strategy="format_only", rationale="social turn has no worker"),
        context_summary="social",
    )
    return FormatterInput(
        task_id=f"voice-liveness-{case.case_id}",
        context_packet=packet,
        response_locale=case.locale,
        profile_facts=_profile_fact(case),
        turn_state=_turn_state(case),
    )


async def _answer(case: _Case, llm: LLMPort) -> FormatterTaskResult:
    harness = Harness(llm=llm)
    agent = FormatterAgent(harness, FORMATTER_CONFIG)
    agent_input = formatter_to_agent_input(
        _formatter_input(case),
        trace_id="trace-voice-liveness",
        thread_id=f"voice-liveness-{case.case_id}",
    )
    output = await harness.execute_with_guardrails(agent, agent_input)
    return formatter_output_to_task_result(
        output,
        task_id=f"voice-liveness-{case.case_id}",
        agent_role=agent.config.role,
    )


@pytest.mark.parametrize("case", _CASES, ids=[item.case_id for item in _CASES])
@pytest.mark.asyncio()
async def test_a_conversational_turn_is_a_live_utterance(case: _Case) -> None:
    generator_provider = _require_independent_providers()

    result = await _answer(case, create_llm_client(get_settings(), generator_provider))

    assert result.status != "failure", f"writer failed on {case.case_id!r}: {result.error}"
    assert result.output is not None, f"no ContentDocument on {case.case_id!r}"
    answer = result.output.plain_text()
    assert answer.strip(), f"empty answer on {case.case_id!r}"

    rubric = RUBRIC if not case.extra.strip() else f"{RUBRIC}\n\nCase-specific: {case.extra.strip()}"
    grade = await _JUDGE.grade(
        {
            "rubric": rubric,
            "generator_provider": generator_provider,
            "pass_threshold": 1.0,
        },
        {
            "user_text": case.user_text,
            "response_locale": case.locale,
            "address_formality": case.formality,
            "known_fact": f"user.preferred_name={case.user_name}" if case.user_name else "none",
            "answer": answer,
        },
    )
    assert grade.passed is True, f"{case.case_id!r} failed liveness: {grade.details}\n{answer}"
