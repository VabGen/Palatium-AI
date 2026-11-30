"""C4: регистр «вы/ты» — состояние хода, а не выбор писателя заново каждый ход.

Аудит 20.11 (§8): поля регистра в ``TurnState`` не было, правило обращения в
``IDENTITY_CORE`` про имя, а не про форму, и в прозе регистр выбирал писатель-LLM. Поэтому
«Здравствуйте… вы» → «Привет… ты» в одном треде не имело владельца.

Ключевое, что защищается тестами:

* свидетельство — только слова пользователя (местоимения/притяжательные), не догадка по
  императиву и не наша собственная проза;
* «высоко»/«тысяча»/«выбор» не дают свидетельства: границы слова, а не поиск подстроки;
* обе формы в одной реплике — противоречие, а не выбор: состояние сохраняется;
* ``unset`` — молчание в промпте, а не выдуманная форма по умолчанию;
* лог хода несёт тот же регистр, что видел писатель (иначе «почему переключилось» не
  восстановить: тексты реплик не логируются, 020).
"""

from __future__ import annotations

from typing import cast

from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.application.services.turn_reasoning_audit import turn_reasoning_fields
from palatium_ai.application.services.turn_state_service import TurnStateService
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.content.content_document import ContentDocument, ParagraphBlock
from palatium_ai.domain.policies.address_formality import AddressFormalityPolicy
from palatium_ai.domain.turn.state import TurnState


def _state(formality: str = "unset") -> TurnState:
    state = TurnState(thread_id="thread-1", policy_version="v1")
    return state.with_address_formality(formality)  # type: ignore[arg-type]  # проверяем значение


def _result() -> FormatterTaskResult:
    document = ContentDocument(
        schema_version=1,
        locale="ru-RU",
        title="",
        blocks=(ParagraphBlock(text="Короткий ответ."),),
        actions=(),
        meta={"confidence": 1, "requires_review": False, "source_refs": [], "interaction": "none"},
    )
    return FormatterTaskResult(
        task_id="task-1",
        agent_role="formatter",
        status="success",
        confidence=0.9,
        requires_review=False,
        output=document,
    )


class TestDetect:
    def test_informal_pronoun_is_evidence(self) -> None:
        assert AddressFormalityPolicy.detect("Ты можешь посмотреть файл?") == "informal"

    def test_formal_pronoun_is_evidence(self) -> None:
        assert AddressFormalityPolicy.detect("Вы можете посмотреть файл?") == "formal"

    def test_possessive_forms_count(self) -> None:
        assert AddressFormalityPolicy.detect("что в твоём файле?") == "informal"
        assert AddressFormalityPolicy.detect("что в вашем файле?") == "formal"

    def test_word_boundaries_do_not_guess(self) -> None:
        # «высоко»/«выбор» и «тысяча» содержат подстроки одной формы, но не обращения.
        assert AddressFormalityPolicy.detect("высоко и выбор") is None
        assert AddressFormalityPolicy.detect("тысяча рублей") is None

    def test_conflicting_forms_are_not_a_choice(self) -> None:
        assert AddressFormalityPolicy.detect("ты или вы — решай") is None

    def test_no_evidence_is_none_not_a_default(self) -> None:
        assert AddressFormalityPolicy.detect("проанализируй файл") is None

    def test_code_fences_do_not_speak_for_the_user(self) -> None:
        # В коде/URL пользователь не обращается к ассистенту; это не свидетельство формы.
        assert AddressFormalityPolicy.detect("```\nselect * from t where x = 'ты'\n```") is None


class TestTurnState:
    def test_default_is_unset(self) -> None:
        assert TurnState(thread_id="t", policy_version="v1").address_formality == "unset"

    def test_update_is_a_copy_not_a_mutation(self) -> None:
        state = _state()
        updated = state.with_address_formality("formal")
        assert state.address_formality == "unset"
        assert updated.address_formality == "formal"


class TestService:
    def test_applies_what_the_user_said(self) -> None:
        updated = TurnStateService.apply_address_formality(_state(), "Слушай, ты тут?")
        assert updated.address_formality == "informal"

    def test_keeps_the_stored_register_without_evidence(self) -> None:
        current = _state("formal")
        assert TurnStateService.apply_address_formality(current, "проанализируй файл") is current

    def test_an_explicit_switch_wins(self) -> None:
        current = _state("formal")
        updated = TurnStateService.apply_address_formality(current, "давай на ты")
        assert updated.address_formality == "informal"


class TestTurnRecord:
    def test_reasoning_carries_the_same_register_the_writer_saw(self) -> None:
        state = cast("AgentGraphState", {"turn_state": _state("formal")})
        fields = turn_reasoning_fields(
            state,
            _result(),
            selected_strategy="format_only",
            response_shape="prose",
        )
        assert fields["address_formality"] == "formal"

    def test_missing_state_is_unset_not_guessed(self) -> None:
        fields = turn_reasoning_fields(
            cast("AgentGraphState", {}),
            _result(),
            selected_strategy="format_only",
            response_shape="prose",
        )
        assert fields["address_formality"] == "unset"
