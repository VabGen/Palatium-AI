"""Golden: итоговый messages[] живого хода (SPEC-003 §9 DoD).

Два уровня одного требования:

1. Ход «сделай полный разбор файла заявка» после санации треда: итоговая сборка
   ``build_messages`` обязана дать ровно четыре типа ролей (``system``/``user``/
   ``assistant``/``tool``), ноль служебных маркеров ``<<<`` и ноль тестовых промптов.
   Реплики, которые санация удаляет, вырезаются **той же** доменной политикой, что и в
   ``scripts/clean_thread_history.py``, — тест не заводит второе правило чистки.
2. Живой writer (Formatter): история приходит провайдеру настоящими репликами, а не полем
   ``dialog_history`` внутри JSON, и ни одна реплика не обрезана посреди текста.

Тест намеренно не вызывает LLM: предмет — порядок и состав сообщений, а не качество прозы.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from palatium_ai.application.agents.formatter.parsing import (
    build_formatter_dialog_messages,
    build_formatter_prompt_parts,
    build_formatter_user_message,
    build_formatter_user_payload,
    decode_formatter_input,
)
from palatium_ai.application.agents.formatter.prompts import FORMATTER_SCHEMA_PROMPT
from palatium_ai.application.services.context_builder import build_messages
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.dialog.history import history_messages
from palatium_ai.domain.dialog.messages import Message
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.memory.known_facts import BLOCK_HEADER, INFERRED_BLOCK_HEADER
from palatium_ai.domain.memory.profile_facts import ProfileFact
from palatium_ai.domain.memory.turns import (
    DialogRole,
    DialogTurn,
    DialogTurnWindow,
)
from palatium_ai.domain.policies.history_sanitation import (
    HistorySanitationPolicy,
    SanitationRegistry,
    sha256_text,
)
from palatium_ai.domain.policies.prompt_assembly import PromptAssemblyParts, PromptAssemblyPolicy
from palatium_ai.domain.turn.state import TurnState

_ATTACHMENT_ID = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
_TEST_PROMPT = "Проанализируй рынок электромобилей и сделай вывод по трём сегментам"
_FACT_AS_USER = "User prefers to be addressed as Gennady"
_HITL = "<<<HITL_CHOICE_RESUME kind=clarify action_id=choice_1>>>"
_ASK = "сделай полный разбор файла заявка"


def _registry() -> SanitationRegistry:
    return SanitationRegistry.model_validate(
        {
            "entries": [
                {
                    "match_kind": "exact",
                    "string": _FACT_AS_USER,
                    "sha256": sha256_text(_FACT_AS_USER),
                    "reason": "fact_as_user",
                    "unit": "line",
                    "why_not_pattern": "одна запись памяти без вариаций",
                    "source": "tests/golden/test_turn_message_assembly.py",
                    "added": "2026-11-20",
                },
                {
                    "match_kind": "exact",
                    "string": _TEST_PROMPT,
                    "sha256": sha256_text(_TEST_PROMPT),
                    "reason": "test_prompt",
                    "unit": "line",
                    "why_not_pattern": "фикстура уникальна целиком",
                    "source": "tests/golden/test_turn_message_assembly.py",
                    "added": "2026-11-20",
                },
            ]
        }
    )


def _raw_thread() -> tuple[DialogTurn, ...]:
    """Тред «как в проде, до санации»: приветствие, мусор, настоящий запрос."""
    rows: tuple[tuple[DialogRole, str], ...] = (
        ("user", "Привет"),
        ("assistant", "Здравствуйте. Чем помочь?"),
        ("user", _FACT_AS_USER),
        ("user", _HITL),
        ("user", _TEST_PROMPT),
        ("assistant", "Прочитал файл целиком — вот разбор."),
        ("user", _ASK),
    )
    return tuple(
        DialogTurn(
            id=UUID(int=index + 1),
            thread_id="thread-dod",
            role=role,
            content=content,
            seq=index,
            created_at=datetime(2026, 11, 19, tzinfo=UTC),
        )
        for index, (role, content) in enumerate(rows)
    )


def _sanitized_window() -> DialogTurnWindow:
    """Окно после ``clean_thread_history --apply`` — решение принимает доменная политика."""
    registry = _registry()
    kept = tuple(turn for turn in _raw_thread() if HistorySanitationPolicy.decide(turn, registry) is None)
    return DialogTurnWindow(thread_id="thread-dod", turns=kept, limit=12)


def _persona() -> Message:
    """Персона хода — правила, а не протокол: служебных маркеров в ней нет (I4)."""
    return Message(
        role="system",
        origin="persona",
        content="Ты ассистент Palatium. Отвечай по-русски и опирайся только на текст вложения.",
    )


def _state() -> TurnState:
    return TurnState(
        thread_id="thread-dod",
        version=3,
        active_document_id=_ATTACHMENT_ID,
        resolved_attachments=(_ATTACHMENT_ID,),
        locale="ru-RU",
        policy_version="2026-11-19",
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
        ProfileFact(
            entry_key="profile:locale",
            slot="user.locale",
            text="Предпочитает русский",
            value="ru-RU",
            user_id="u-1",
            origin="extract",
            trust="inferred",
            confidence=0.6,
        ),
    )


def _tool_result() -> Message:
    return Message(
        role="tool",
        origin="tool_result",
        content="Заявка на отпуск. Прошу предоставить отпуск с 1 декабря на 14 календарных дней.",
        tool_call_id="call-read-1",
        tool_name="read_attachment",
    )


def test_dod_turn_has_four_role_types_and_no_sanitation_leftovers() -> None:
    assembly = build_messages(
        persona=_persona(),
        state=_state(),
        user_text=_ASK,
        token_budget=60_000,
        facts=_facts(),
        history=history_messages(_sanitized_window()),
        tool_results=(_tool_result(),),
    )

    roles = {message.role for message in assembly.messages}
    assert roles == {"system", "user", "assistant", "tool"}

    contents = "\n".join(message.content for message in assembly.messages)
    assert "<<" not in contents
    assert _TEST_PROMPT not in contents
    assert _FACT_AS_USER not in contents

    origins = [message.origin for message in assembly.messages]
    assert origins[0] == "persona"
    assert "memory_facts" in origins  # KNOWN FACTS — системный блок, не реплика
    assert "turn_state" in origins  # ACTIVE DOCUMENT — идентификаторы, без имён файлов
    assert assembly.messages[-1].role == "user"
    assert assembly.messages[-1].origin == "user_typed"
    assert assembly.messages[-1].content == _ASK

    # I5: ни одно сообщение не заканчивается обрезкой «…».
    assert not any(message.content.rstrip().endswith("…") for message in assembly.messages)


def test_active_document_block_names_only_the_known_identifier() -> None:
    assembly = build_messages(
        persona=_persona(),
        state=_state(),
        user_text=_ASK,
        token_budget=60_000,
        facts=(),
        history=(),
        tool_results=(),
    )
    document = next(message for message in assembly.messages if message.origin == "turn_state")

    assert str(_ATTACHMENT_ID) in document.content
    assert ".docx" not in document.content  # имя файла не выдумывается (I7)


def _social_input(window: DialogTurnWindow | None) -> FormatterInput:
    return FormatterInput(
        task_id="t-dod",
        context_packet=ContextPacket(
            task_id="t-dod",
            user_text=_ASK,
            task_kind="knowledge_request",
            route="formatter",
            route_plan="format",
            requires_mcp=False,
            candidate_capabilities=(),
            execution_plan=ToolExecutionPlan(
                strategy="reason_only",
                requires_tool_call=False,
                rationale="no tool",
            ),
            context_summary="turn without a worker draft",
        ),
        worker_summary="",
        dialog_window=window,
    )


def test_formatter_receives_history_as_real_roles_not_a_payload_field() -> None:
    task = _social_input(_sanitized_window())
    payload = build_formatter_user_payload(task)
    assembled = PromptAssemblyPolicy.assemble(
        PromptAssemblyParts(
            system_identity=FORMATTER_SCHEMA_PROMPT,
            dialog_messages=build_formatter_dialog_messages(task),
            user_content=build_formatter_user_message(payload),
        )
    )
    PromptAssemblyPolicy.assert_tier_invariants(assembled)

    assert "dialog_history" not in payload
    dialog = [message for message in assembled.messages if message.role in {"user", "assistant"}][:-1]
    assert dialog, "social/format turn without a worker draft must see the prior turns"
    assert {"user", "assistant"} <= {message.role for message in dialog}
    assert all("<<" not in message.content for message in dialog)
    assert all(_TEST_PROMPT not in message.content for message in dialog)
    assert all(not message.content.rstrip().endswith("…") for message in dialog)

    # Аск — последнее слово, и оно приходит обычной user-репликой, а не полем JSON.
    last = assembled.messages[-1]
    assert last.role == "user"
    assert _ASK in last.content


def test_formatter_live_prompt_carries_known_facts_and_the_active_document() -> None:
    """SPEC-003 §4 / SPEC-005: факты о пользователе и документ хода — в системном тире.

    До этой волны форматер видел только черновик воркера и обрезки истории: имя
    пользователя и «с каким файлом идёт ход» приходили, лишь если о них случайно
    упоминалось в тексте. Здесь закреплён живой путь (``to_prompt_parts``), а не
    контрактный: именно он уходит провайдеру.
    """
    task = _social_input(_sanitized_window()).model_copy(update={"profile_facts": _facts(), "turn_state": _state()})

    parts = build_formatter_prompt_parts(
        task,
        system_identity=FORMATTER_SCHEMA_PROMPT,
        user_content=build_formatter_user_message(build_formatter_user_payload(task)),
    )
    assembled = PromptAssemblyPolicy.assemble(parts)
    PromptAssemblyPolicy.assert_tier_invariants(assembled)

    system = "\n".join(message.content for message in assembled.messages if message.role == "system")
    assert "Геннадий" in system  # KNOWN FACTS — из профиля, а не из персоны ассистента (I8)
    assert str(_ATTACHMENT_ID) in system  # ACTIVE DOCUMENT — измеренный id
    assert ".docx" not in system  # имя файла не выдумывается (I7)
    # Персона пути документирует закрытый протокол ``<<<…>>>`` — это инструкция, а не реплика
    # диалога, поэтому маркер в ней законен. В блоках данных маркера быть не может: там только
    # то, что пришло из профиля и состояния хода.
    assert "<<" not in parts.known_facts_block
    assert "<<" not in parts.turn_state_block


def test_formatter_prompt_is_built_by_the_turn_context_owner() -> None:
    """Порядок и роли собирает ``TurnContext``, а не агент: иначе появится вторая сборка."""
    context = decode_formatter_input(
        {
            "context_packet_json": _social_input(None).context_packet.model_dump_json(),
            "response_locale": "ru-RU",
            "profile_facts_json": '[{"entry_key": "profile:name", "slot": "user.preferred_name", '
            '"text": "Геннадий", "value": "Геннадий", "user_id": "u-1", "origin": "user_hitl", '
            '"trust": "verified", "confidence": 0.95}]',
            "turn_state_json": _state().model_dump_json(),
        }
    )

    parts = build_formatter_prompt_parts(
        context,
        system_identity=FORMATTER_SCHEMA_PROMPT,
        user_content=build_formatter_user_message(build_formatter_user_payload(context)),
    )

    assert "Геннадий" in parts.known_facts_block
    assert str(_ATTACHMENT_ID) in parts.turn_state_block
    assert parts.dialog_messages == ()


def test_inferred_profile_fact_never_sits_under_the_known_facts_header() -> None:
    """D4b (SPEC-005 §4): догадка идёт своим блоком, а не строкой под ``KNOWN FACTS``.

    Это поведение промпта, а не разметки: модель читает заголовок блока как статус факта,
    поэтому подделка подтверждённости выведенным значением — дефект ответа, а не косметика.
    """
    task = _social_input(_sanitized_window()).model_copy(update={"profile_facts": _facts(), "turn_state": _state()})

    parts = build_formatter_prompt_parts(
        task,
        system_identity=FORMATTER_SCHEMA_PROMPT,
        user_content=build_formatter_user_message(build_formatter_user_payload(task)),
    )
    assembled = PromptAssemblyPolicy.assemble(parts)
    PromptAssemblyPolicy.assert_tier_invariants(assembled)

    assert "Геннадий" in parts.known_facts_block
    assert "Предпочитает русский" not in parts.known_facts_block
    assert parts.profile_inferred_block.startswith(INFERRED_BLOCK_HEADER)
    assert "Предпочитает русский" in parts.profile_inferred_block

    context = next(
        message.content
        for message in assembled.messages
        if message.role == "system" and "Context (session / retrieval)" in message.content
    )
    assert context.index(BLOCK_HEADER) < context.index(INFERRED_BLOCK_HEADER)


def test_corrupt_profile_and_turn_state_degrade_to_silence_not_to_a_guess() -> None:
    """Битый профиль/состояние — отсутствие блока, а не подстановка чужого значения."""
    decoded = decode_formatter_input(
        {
            "context_packet_json": _social_input(None).context_packet.model_dump_json(),
            "response_locale": "ru-RU",
            "profile_facts_json": "{not json",
            "turn_state_json": '{"thread_id": "t", "active_document_id": "not-a-uuid"}',
        }
    )

    parts = build_formatter_prompt_parts(
        decoded,
        system_identity=FORMATTER_SCHEMA_PROMPT,
        user_content=build_formatter_user_message(build_formatter_user_payload(decoded)),
    )

    assert decoded.profile_facts == ()
    assert decoded.turn_state is None
    assert parts.known_facts_block == ""
    assert parts.turn_state_block == ""
