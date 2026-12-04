# tests/contract/test_memory_blocks_separation.py

"""Блоки памяти в промпте разделены по достоверности (D4b).

До этой волны подтверждённый и выведенный факт лежали в **одном** блоке ``KNOWN FACTS``:
различие держалось только пометкой в конце строки. Модель видела заголовок «известные факты»
над догадкой, а первая строка блока была неотличима по статусу от второй.

Здесь закреплено:

* два блока — два ``Message`` с разными ``origin`` (``memory_facts`` / ``memory_inferred``);
* блок догадок никогда не называется ``KNOWN FACTS``: статус нельзя потерять, отрезав
  хвост строки;
* ни один блок не смешивает подтверждённое с выведенным;
* порядок один во всех трёх путях (``build_messages``, ``PromptAssemblyParts``, wire):
  подтверждённые → неподтверждённые → документ хода.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from palatium_ai.application.services.context_builder import build_messages
from palatium_ai.application.services.turn_context import TurnContext
from palatium_ai.domain.dialog.messages import Message
from palatium_ai.domain.memory.known_facts import (
    BLOCK_HEADER,
    INFERRED_BLOCK_HEADER,
    render_fact_blocks,
)
from palatium_ai.domain.memory.profile_facts import ProfileFact
from palatium_ai.domain.memory.recent_notes import (
    BLOCK_HEADER as NOTES_HEADER,
    render_recent_notes,
)
from palatium_ai.domain.policies.prompt_assembly import PromptAssemblyParts, PromptAssemblyPolicy
from palatium_ai.domain.turn.state import TurnState

_VERIFIED_TEXT = "Тебя зовут Геннадий"
_INFERRED_TEXT = "Возможно, работаешь в Ромашке"


def _fact(*, text: str, trust: str, slot: str | None, entry_key: str) -> ProfileFact:
    return ProfileFact(
        entry_key=entry_key,
        slot=slot,  # type: ignore[arg-type]
        text=text,
        value=text,
        user_id="user-1",
        origin="user_hitl" if trust == "verified" else "extract",  # type: ignore[arg-type]
        trust=trust,  # type: ignore[arg-type]
        confidence=0.9 if trust == "verified" else 0.4,
        importance=0.5,
        valid_at=datetime(2026, 11, 21, tzinfo=UTC),
    )


def _verified() -> ProfileFact:
    return _fact(text=_VERIFIED_TEXT, trust="verified", slot="user.preferred_name", entry_key="p:name")


def _inferred() -> ProfileFact:
    return _fact(text=_INFERRED_TEXT, trust="inferred", slot=None, entry_key="add-org")


def test_two_trust_levels_are_two_messages_with_different_origins() -> None:
    blocks = render_fact_blocks((_verified(), _inferred()), locale="ru-RU")

    assert len(blocks) == 2
    assert blocks[0].origin == "memory_facts"
    assert blocks[1].origin == "memory_inferred"
    assert blocks[0].role == blocks[1].role == "system"


def test_verified_bank_is_headed_as_facts_and_holds_no_hedge() -> None:
    blocks = render_fact_blocks((_verified(),), locale="ru-RU")

    assert len(blocks) == 1
    assert blocks[0].content.startswith(BLOCK_HEADER)
    assert _VERIFIED_TEXT in blocks[0].content
    assert "не подтверждено" not in blocks[0].content


def test_inferred_bank_is_never_headed_as_known_facts() -> None:
    """Отрезав хвост строки, статус догадки теряться не должен: он в заголовке блока."""
    blocks = render_fact_blocks((_inferred(),), locale="ru-RU")

    assert len(blocks) == 1
    assert blocks[0].origin == "memory_inferred"
    assert blocks[0].content.startswith(INFERRED_BLOCK_HEADER)
    assert BLOCK_HEADER not in blocks[0].content
    assert "[не подтверждено]" in blocks[0].content


def test_no_bank_mixes_trust_levels() -> None:
    blocks = render_fact_blocks((_inferred(), _verified()), locale="ru-RU")

    assert len(blocks) == 2
    assert blocks[0].content.startswith(BLOCK_HEADER), "подтверждённые идут первыми, порядок — контракт"
    assert _INFERRED_TEXT not in blocks[0].content
    assert _VERIFIED_TEXT not in blocks[1].content


def test_empty_profile_means_no_blocks_at_all() -> None:
    assert render_fact_blocks((), locale="ru-RU") == ()


def test_marker_and_blank_lines_are_dropped_per_bank() -> None:
    blocks = render_fact_blocks(
        (
            _fact(text="Имя <<<from contract>>>", trust="verified", slot="user.preferred_name", entry_key="p:name"),
            _fact(text="   ", trust="inferred", slot=None, entry_key="add-blank"),
        ),
        locale="ru-RU",
    )

    assert blocks == ()


def test_live_parts_keep_the_two_banks_apart() -> None:
    """Живой путь: два поля, а не один конкатенированный текст (иначе — снова один блок)."""
    parts = PromptAssemblyParts(
        system_identity="id",
        known_facts_block=f"{BLOCK_HEADER}\n- {_VERIFIED_TEXT}",
        profile_inferred_block=f"{INFERRED_BLOCK_HEADER}\n- {_INFERRED_TEXT} [не подтверждено]",
        user_content="привет",
    )

    assembled = PromptAssemblyPolicy.assemble(parts)
    context = assembled.messages[1]

    assert context.role == "system"
    assert context.content.index(BLOCK_HEADER) < context.content.index(INFERRED_BLOCK_HEADER)
    assert _VERIFIED_TEXT in context.content
    assert _INFERRED_TEXT in context.content


def test_wire_puts_the_inferred_bank_after_the_verified_one_and_before_the_document() -> None:
    parts = PromptAssemblyParts(
        system_identity="id",
        known_facts_block=f"{BLOCK_HEADER}\n- {_VERIFIED_TEXT}",
        profile_inferred_block=f"{INFERRED_BLOCK_HEADER}\n- {_INFERRED_TEXT} [не подтверждено]",
        turn_state_block="ACTIVE DOCUMENT:\nthread-1",
        user_content="привет",
    )

    content = PromptAssemblyPolicy.assemble(parts).messages[1].content

    assert content.index(BLOCK_HEADER) < content.index(INFERRED_BLOCK_HEADER) < content.index("ACTIVE DOCUMENT:")


def test_inferred_bank_alone_never_claims_known_facts() -> None:
    parts = PromptAssemblyParts(
        system_identity="id",
        profile_inferred_block=f"{INFERRED_BLOCK_HEADER}\n- {_INFERRED_TEXT} [не подтверждено]",
        user_content="привет",
    )

    assembled = PromptAssemblyPolicy.assemble(parts)
    system = "\n".join(message.content for message in assembled.messages if message.role == "system")

    assert INFERRED_BLOCK_HEADER in system
    assert BLOCK_HEADER not in system


def test_inferred_origin_is_a_system_message() -> None:
    """I4: ``memory_inferred`` — факт о пользователе, а не речь и не результат инструмента."""
    block = render_fact_blocks((_inferred(),), locale="ru-RU")[0]

    assert block.role == "system"
    assert isinstance(block, Message)


def _state() -> TurnState:
    return TurnState(
        thread_id="thread-d4b",
        active_document_id=UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc"),
        resolved_attachments=(UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc"),),
        locale="ru-RU",
        policy_version="v1",
    )


def test_contract_path_keeps_two_fact_messages_before_the_document() -> None:
    """``build_messages``: два банка — две реплики, обе до ``ACTIVE DOCUMENT``."""
    assembly = build_messages(
        persona=Message(role="system", origin="persona", content="Ты ассистент Palatium."),
        state=_state(),
        user_text="как меня зовут?",
        token_budget=60_000,
        facts=(_inferred(), _verified()),
    )

    origins = [message.origin for message in assembly.messages]
    assert origins[:4] == ["persona", "memory_facts", "memory_inferred", "turn_state"]
    assert _VERIFIED_TEXT not in assembly.messages[2].content
    assert _INFERRED_TEXT not in assembly.messages[1].content


def test_turn_context_exposes_both_banks_to_the_wire() -> None:
    context = TurnContext(
        persona_text="Ты ассистент Palatium.",
        user_text="как меня зовут?",
        facts=(_verified(), _inferred()),
        state=_state(),
    )

    parts = context.to_prompt_parts(system_identity="Ты ассистент Palatium.", user_content="как меня зовут?")

    assert parts.known_facts_block.startswith(BLOCK_HEADER)
    assert parts.profile_inferred_block.startswith(INFERRED_BLOCK_HEADER)
    assert _INFERRED_TEXT not in parts.known_facts_block
    assert _VERIFIED_TEXT not in parts.profile_inferred_block


def test_turn_context_has_no_bank_when_there_is_nothing_to_say() -> None:
    context = TurnContext(persona_text="Ты ассистент Palatium.", user_text="привет", state=_state())

    parts = context.to_prompt_parts(system_identity="Ты ассистент Palatium.", user_content="привет")

    assert parts.known_facts_block == ""
    assert parts.profile_inferred_block == ""
    assert parts.recent_notes_block == ""


def test_recent_notes_are_a_third_block_after_the_document() -> None:
    """D4b-2: пин пользователя — свой блок, не строка в фактах и не memory hint."""
    notes = ("сравни файлы A и B", "   ", "не пересказывай файл целиком")
    blocks = render_recent_notes(notes)

    assert blocks is not None
    assert blocks.origin == "memory_notes"
    assert blocks.role == "system"
    assert blocks.content.startswith(NOTES_HEADER)
    assert blocks.content.count("- ") == 2
    assert "сравни файлы A и B" in blocks.content


def test_recent_notes_reject_service_markers_instead_of_patching_them() -> None:
    assert render_recent_notes(("пин <<<HITL_CHOICE_RESUME>>>",)) is None


def test_contract_path_places_notes_after_the_document() -> None:
    assembly = build_messages(
        persona=Message(role="system", origin="persona", content="Ты ассистент Palatium."),
        state=_state(),
        user_text="сравни",
        token_budget=60_000,
        facts=(_verified(),),
        recent_notes=("сравни файлы A и B",),
    )

    origins = [message.origin for message in assembly.messages]
    # Document + ADDRESS FORMALITY both use origin turn_state (P3b formal default).
    assert origins[:6] == [
        "persona",
        "memory_facts",
        "turn_state",
        "turn_state",
        "memory_notes",
        "user_typed",
    ]


def test_turn_context_exposes_notes_to_the_wire() -> None:
    context = TurnContext(
        persona_text="Ты ассистент Palatium.",
        user_text="сравни",
        recent_notes=("сравни файлы A и B",),
        state=_state(),
    )

    parts = context.to_prompt_parts(system_identity="Ты ассистент Palatium.", user_content="сравни")

    assert parts.recent_notes_block.startswith(NOTES_HEADER)
    assert "сравни файлы A и B" in parts.recent_notes_block
    assert "сравни файлы A и B" not in parts.known_facts_block
