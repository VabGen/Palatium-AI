# tests/contract/test_build_messages.py

"""Сборка контекста хода: порядок блоков и бюджет без обрезки (SPEC-003 §4, I4/I5).

Контракт ``build_messages``:

* порядок фиксирован и объясним: persona → KNOWN FACTS → PROFILE (UNCONFIRMED) →
  ACTIVE DOCUMENT → compaction → последние ходы → tool_results → user;
* роль реплики — из её происхождения: tool-результат никогда не становится речью
  пользователя (I4), факты о пользователе — ``system``, а не реплика (I8);
* бюджет не лечится обрезкой: старые tool-результаты заменяются заглушкой, затем
  выбрасываются целые ходы; если не сходится — ``ValueError``, а не полфразы (I5).
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from palatium_ai.application.services.context_builder import PromptAssembly, build_messages
from palatium_ai.domain.dialog.messages import Message
from palatium_ai.domain.memory.known_facts import INFERRED_BLOCK_HEADER
from palatium_ai.domain.memory.profile_facts import ProfileFact
from palatium_ai.domain.turn.document_block import BLOCK_HEADER as DOC_HEADER
from palatium_ai.domain.turn.state import TurnState

_USER = "user-1"
_POLICY = "policy-v1"


def _persona(text: str = "Ты ассистент Palatium.") -> Message:
    return Message(role="system", origin="persona", content=text)


def _state(*, attachments: tuple[UUID, ...] = (), active: UUID | None = None) -> TurnState:
    state = TurnState(
        thread_id="th-build",
        policy_version=_POLICY,
        resolved_attachments=attachments,
        locale="ru-RU",
    )
    if active is not None:
        state = state.with_active_document(active)
    return state


def _fact(
    *,
    text: str = "Тебя зовут Геннадий",
    trust: str = "verified",
    slot: str = "user.preferred_name",
    value: str = "Геннадий",
) -> ProfileFact:
    return ProfileFact(
        entry_key=f"k-{value}",
        slot=slot,  # type: ignore[arg-type]
        text=text,
        value=value,
        user_id=_USER,
        origin="user_hitl",  # type: ignore[arg-type]
        trust=trust,  # type: ignore[arg-type]
        confidence=0.9,
    )


def _user(text: str) -> Message:
    return Message(role="user", origin="user_typed", content=text)


def _assistant(text: str) -> Message:
    return Message(role="assistant", origin="history", content=text)


def _tool(body: str, call_id: str = "call_1", name: str = "read_attachment") -> Message:
    return Message(role="tool", origin="tool_result", content=body, tool_call_id=call_id, tool_name=name)


# --- порядок блоков -------------------------------------------------------------


def test_blocks_are_assembled_in_the_declared_order() -> None:
    attachment_id = uuid4()
    state = _state(attachments=(attachment_id,), active=attachment_id)
    compaction = Message(role="system", origin="compaction", content="[context_compacted] цель: разбор")

    assembly = build_messages(
        persona=_persona(),
        state=state,
        facts=(_fact(),),
        history=(compaction, _user("первый вопрос"), _assistant("первый ответ")),
        tool_results=(_tool("текст файла"),),
        user_text="сделай полный разбор",
        token_budget=5_000,
    )

    kinds = [(message.role, message.origin) for message in assembly.messages]
    assert kinds == [
        ("system", "persona"),
        ("system", "memory_facts"),
        ("system", "turn_state"),
        ("system", "turn_state"),  # ADDRESS FORMALITY (SED default formal on unset)
        ("system", "compaction"),
        ("user", "user_typed"),
        ("assistant", "history"),
        ("tool", "tool_result"),
        ("user", "user_typed"),
    ]
    assert assembly.messages[-1].content == "сделай полный разбор"
    assert assembly.compacted is True


def test_empty_profile_and_turn_state_add_no_blocks() -> None:
    assembly = build_messages(
        persona=_persona(),
        state=_state(),
        user_text="привет",
        token_budget=1_000,
    )

    # P3b: unset address_formality still emits ADDRESS FORMALITY (formal / «вы»).
    assert [message.origin for message in assembly.messages] == ["persona", "turn_state", "user_typed"]
    assert assembly.compacted is False


def test_known_facts_keep_trust_mark_for_unverified_only() -> None:
    """D4b: догадка уходит в свой банк, подтверждённое остаётся без оговорки."""
    assembly = build_messages(
        persona=_persona(),
        state=_state(),
        facts=(
            _fact(text="Тебя зовут Геннадий", trust="verified", value="Геннадий"),
            _fact(text="Возможно, язык — казахский", trust="inferred", slot="user.locale", value="kk-KZ"),
        ),
        user_text="как меня зовут?",
        token_budget=2_000,
    )
    verified_block = next(message for message in assembly.messages if message.origin == "memory_facts")
    inferred_block = next(message for message in assembly.messages if message.origin == "memory_inferred")

    assert "Тебя зовут Геннадий" in verified_block.content
    assert verified_block.content.splitlines()[1].endswith("Геннадий")
    assert "[не подтверждено]" not in verified_block.content
    # Статус догадки держит её собственный блок: заголовок + пометка в строке.
    assert inferred_block.content.splitlines()[0] == INFERRED_BLOCK_HEADER
    assert "[не подтверждено]" in inferred_block.content
    assert "Возможно, язык — казахский" not in verified_block.content


# --- состояние хода: только идентификаторы, без выдуманных имён -----------------


def test_active_document_block_names_only_known_identifiers() -> None:
    attachment_id = uuid4()
    state = _state(attachments=(attachment_id,), active=attachment_id)

    assembly = build_messages(persona=_persona(), state=state, user_text="разбери", token_budget=1_000)
    block = next(message for message in assembly.messages if message.origin == "turn_state")

    assert block.content.startswith(DOC_HEADER)
    assert str(attachment_id) in block.content
    # Ни одного имени файла: в TurnState их нет, а выдумать = нарушить I7.
    assert ".docx" not in block.content
    assert ".pdf" not in block.content


def test_several_files_do_not_get_an_invented_active_document() -> None:
    first, second = uuid4(), uuid4()
    state = _state(attachments=(first, second))

    assembly = build_messages(persona=_persona(), state=state, user_text="что в файлах?", token_budget=1_000)
    block = next(message for message in assembly.messages if message.origin == "turn_state")

    assert "active_document_id" not in block.content
    assert str(first) in block.content
    assert str(second) in block.content


# --- роли: tool-результат не становится речью пользователя (I4) ------------------


def test_tool_results_keep_tool_role_and_call_id() -> None:
    assembly = build_messages(
        persona=_persona(),
        state=_state(),
        tool_results=(_tool("содержимое файла"),),
        user_text="что написано?",
        token_budget=1_000,
    )
    tool_message = next(message for message in assembly.messages if message.role == "tool")

    assert tool_message.tool_call_id == "call_1"
    assert tool_message.content == "содержимое файла"
    assert all(message.role != "user" or message.origin == "user_typed" for message in assembly.messages)


def test_tool_results_in_history_are_rejected() -> None:
    with pytest.raises(ValueError, match="tool results come via tool_results"):
        build_messages(
            persona=_persona(),
            state=_state(),
            history=(_tool("обходной путь"),),
            user_text="вопрос",
            token_budget=1_000,
        )


def test_persona_must_be_system_persona_message() -> None:
    with pytest.raises(ValueError, match="persona must be system/persona"):
        build_messages(
            persona=Message(role="system", origin="history", content="подмена персоны"),
            state=_state(),
            user_text="вопрос",
            token_budget=1_000,
        )


def test_empty_ask_is_rejected() -> None:
    with pytest.raises(ValueError, match="user_text must not be empty"):
        build_messages(persona=_persona(), state=_state(), user_text="   ", token_budget=1_000)


# --- бюджет (I5) ----------------------------------------------------------------


def test_over_budget_drops_oldest_whole_turns_instead_of_truncating() -> None:
    history = (
        _user("старый-" + "а" * 400),
        _assistant("ответ-" + "б" * 400),
        _user("новый-" + "в" * 400),
    )
    assembly = build_messages(
        persona=_persona(),
        state=_state(),
        history=history,
        user_text="продолжай",
        token_budget=200,
    )

    assert assembly.tokens_used <= assembly.token_budget
    contents = [message.content for message in assembly.messages]
    assert "старый-" + "а" * 400 not in contents
    assert any(content.startswith("новый-") and content.endswith("в" * 400) for content in contents)


def test_old_tool_results_become_placeholders_before_turns_are_dropped() -> None:
    big_body = "ДАННЫЕ " * 500
    history = (_user("прочитай файл"), _assistant("читаю"))
    assembly = build_messages(
        persona=_persona(),
        state=_state(),
        history=history,
        tool_results=(_tool(big_body, call_id="call_old"), _tool("свежий текст", call_id="call_new")),
        user_text="что в файле?",
        token_budget=300,
        keep_last_tool_results=1,
    )

    tools = [message for message in assembly.messages if message.role == "tool"]
    assert len(tools) == 2
    assert tools[0].tool_call_id == "call_old"
    assert tools[0].content.startswith("[прочитано:")
    assert tools[1].content == "свежий текст"
    assert assembly.cleared_tool_results == 1
    assert assembly.tokens_used <= assembly.token_budget


def test_budget_that_cannot_hold_the_ask_fails_closed() -> None:
    with pytest.raises(ValueError, match="not droppable"):
        build_messages(
            persona=_persona("П" * 4_000),
            state=_state(),
            user_text="вопрос",
            token_budget=10,
        )


def test_no_message_is_ever_shortened() -> None:
    long_turn = "фраза " * 300
    assembly = build_messages(
        persona=_persona(),
        state=_state(),
        history=(_user(long_turn),),
        user_text="дальше",
        token_budget=100,
    )

    contents = [message.content for message in assembly.messages]
    assert long_turn not in contents, "целый ход либо есть, либо его нет"
    assert all("…" not in content for content in contents)


def test_returns_prompt_assembly_contract() -> None:
    assembly = build_messages(persona=_persona(), state=_state(), user_text="вопрос", token_budget=50)

    assert isinstance(assembly, PromptAssembly)
    assert assembly.token_budget == 50
    assert assembly.tokens_used <= 50
