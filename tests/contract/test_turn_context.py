"""Контракт ``TurnContext`` (SPEC-003 §4/§5): один сборщик контекста хода, два выхода.

Что здесь закреплено:

* контрактный выход (``to_prompt_assembly``) не работает без измеренного ``TurnState``:
  угадать, с каким файлом идёт ход, нельзя (SPEC-002 §4, I6);
* живой выход (``to_prompt_parts``) кладёт факты и документ хода в context-тир, а историю —
  живыми репликами; порядок блоков совпадает с ``build_messages``;
* у блока есть один владелец разметки: текст факта в обоих выходах побайтово один и тот же;
* ``tool_results`` — отдельный источник: в истории им не место (I4).
"""

from __future__ import annotations

from uuid import UUID

import pytest

from pydantic import ValidationError

from palatium_ai.application.services.turn_context import TurnContext
from palatium_ai.domain.dialog.messages import Message
from palatium_ai.domain.memory.known_facts import BLOCK_HEADER as FACTS_HEADER
from palatium_ai.domain.memory.profile_facts import ProfileFact
from palatium_ai.domain.policies.prompt_assembly import PromptAssemblyPolicy
from palatium_ai.domain.turn.address_block import BLOCK_HEADER as ADDRESS_HEADER
from palatium_ai.domain.turn.document_block import BLOCK_HEADER as DOCUMENT_HEADER
from palatium_ai.domain.turn.state import TurnState

_DOC = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
_ASK = "покажи краткое резюме заявки"
_PERSONA_TEXT = "Ты ассистент Palatium. Отвечай по-русски."


def _state(*, active: UUID | None = _DOC) -> TurnState:
    return TurnState(
        thread_id="thread-contract",
        active_document_id=active,
        resolved_attachments=(_DOC,),
        locale="ru-RU",
        policy_version="v1",
    )


def _facts() -> tuple[ProfileFact, ...]:
    return (
        ProfileFact(
            entry_key="profile:name",
            slot="user.preferred_name",
            text="Геннадий",
            value="Геннадий",
            user_id="u-1",
            origin="user_hitl",
            trust="verified",
            confidence=0.95,
        ),
    )


def _persona() -> Message:
    return Message(role="system", origin="persona", content=_PERSONA_TEXT)


def _history() -> tuple[Message, ...]:
    return (
        Message(role="user", origin="user_typed", content="привет"),
        Message(role="assistant", origin="history", content="здравствуйте"),
    )


def test_contract_path_refuses_to_guess_the_document() -> None:
    """Без ``TurnState`` контрактный путь падает до модели, а не рисует пустой блок."""
    context = TurnContext(persona_text=_PERSONA_TEXT, user_text=_ASK)

    with pytest.raises(ValueError, match="TurnState"):
        context.to_prompt_assembly(persona=_persona())


def test_live_path_skips_the_document_block_when_state_is_unknown() -> None:
    """Неизмеренное состояние — молчание, а не строка «файла нет»."""
    parts = TurnContext(persona_text=_PERSONA_TEXT, user_text=_ASK).to_prompt_parts(
        system_identity=_PERSONA_TEXT,
        user_content=_ASK,
    )

    assert parts.turn_state_block == ""
    assert parts.known_facts_block == ""
    assert DOCUMENT_HEADER not in (parts.known_facts_block + parts.turn_state_block)


def test_live_parts_put_facts_then_document_into_the_context_tier() -> None:
    context = TurnContext(
        persona_text=_PERSONA_TEXT,
        user_text=_ASK,
        facts=_facts(),
        history=_history(),
        state=_state(),
    )

    parts = context.to_prompt_parts(system_identity=_PERSONA_TEXT, user_content=_ASK)
    assembled = PromptAssemblyPolicy.assemble(parts)
    PromptAssemblyPolicy.assert_tier_invariants(assembled)

    system = assembled.messages[1]
    assert system.role == "system"
    assert FACTS_HEADER in system.content
    assert DOCUMENT_HEADER in system.content
    # Порядок как у ``build_messages``: факты о пользователе, затем документ хода.
    assert system.content.index(FACTS_HEADER) < system.content.index(DOCUMENT_HEADER)
    assert str(_DOC) in system.content
    assert ".docx" not in system.content  # имя файла не выдумывается (I7)


def test_history_arrives_as_real_roles_and_the_ask_is_last() -> None:
    context = TurnContext(
        persona_text=_PERSONA_TEXT,
        user_text=_ASK,
        history=_history(),
        state=_state(),
    )

    assembled = PromptAssemblyPolicy.assemble(context.to_prompt_parts(system_identity=_PERSONA_TEXT, user_content=_ASK))

    # [stable system, context system, история…, аск]
    assert [message.role for message in assembled.messages[2:]] == ["user", "assistant", "user"]
    assert assembled.messages[-1].content == _ASK
    assert assembled.messages[-1].role == "user"


def test_both_outputs_share_one_rendering_of_the_facts() -> None:
    """Два выхода не должны разойтись в разметке: текст факта один и тот же."""
    context = TurnContext(
        persona_text=_PERSONA_TEXT,
        user_text=_ASK,
        facts=_facts(),
        history=_history(),
        state=_state(),
    )

    parts = context.to_prompt_parts(system_identity=_PERSONA_TEXT, user_content=_ASK)
    assembly = context.to_prompt_assembly(persona=_persona())

    fact_message = next(message for message in assembly.messages if message.origin == "memory_facts")
    assert fact_message.content in parts.known_facts_block
    assert assembly.messages[0].content == _PERSONA_TEXT


def test_tool_results_are_not_history() -> None:
    """Два источника tool-результатов удвоили бы тело файла в промпте (I4)."""
    with pytest.raises(ValidationError, match="tool_results"):
        TurnContext(
            persona_text=_PERSONA_TEXT,
            user_text=_ASK,
            history=(
                Message(
                    role="tool",
                    origin="tool_result",
                    content="текст вложения",
                    tool_call_id="call-1",
                    tool_name="read_attachment",
                ),
            ),
            state=_state(),
        )


def test_live_parts_accept_an_empty_document_list_without_an_active_one() -> None:
    """Два файла и никакого активного: блок перечисляет id и не выбирает за пользователя."""
    context = TurnContext(
        persona_text=_PERSONA_TEXT,
        user_text=_ASK,
        state=_state(active=None),
    )

    parts = context.to_prompt_parts(system_identity=_PERSONA_TEXT, user_content=_ASK)

    assert str(_DOC) in parts.turn_state_block
    assert "active_document_id" not in parts.turn_state_block


def test_the_register_is_state_in_both_outputs_and_never_a_user_word() -> None:
    """C4: «вы/ты» едет system-репликой в обоих выходах; в user-реплике — только аск (I4)."""
    state = _state().with_address_formality("formal")
    context = TurnContext(
        persona_text=_PERSONA_TEXT,
        user_text=_ASK,
        history=_history(),
        state=state,
    )

    parts = context.to_prompt_parts(system_identity=_PERSONA_TEXT, user_content=_ASK)
    assembly = context.to_prompt_assembly(persona=_persona())

    assert ADDRESS_HEADER in parts.address_formality_block
    register_messages = [message for message in assembly.messages if ADDRESS_HEADER in message.content]
    assert register_messages, "the contract path must carry the register to the writer"
    assert [message.role for message in register_messages] == ["system"]
    assert assembly.messages[-1].role == "user"
    assert assembly.messages[-1].content == _ASK


def test_no_register_evidence_means_sed_default_formal_block() -> None:
    """P3b: ``unset`` → formal («вы») in the prompt — SED default, not silence / «ты»."""
    context = TurnContext(
        persona_text=_PERSONA_TEXT,
        user_text=_ASK,
        state=_state(),
    )

    parts = context.to_prompt_parts(system_identity=_PERSONA_TEXT, user_content=_ASK)
    assembly = context.to_prompt_assembly(persona=_persona())

    assert ADDRESS_HEADER in parts.address_formality_block
    assert "form: formal" in parts.address_formality_block
    assert any(ADDRESS_HEADER in message.content for message in assembly.messages)
