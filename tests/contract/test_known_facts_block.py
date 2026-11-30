# tests/contract/test_known_facts_block.py

"""Блоки фактов о пользователе (SPEC-005 §5 п.2) — правила рендера.

Что держит I8 на уровне промпта:

* источник — ``ProfileFact`` (проекция ``memory.entries``), а не свободные ``memory_hits``;
* достоверность видна в тексте: у банка догадок свой заголовок и пометка в строке;
* блок не описывает ассистента и не содержит служебных маркеров (I4);
* пустой банк не превращается в системное сообщение с одним заголовком.

Само разделение банков (два ``Message``, два origin, порядок) закреплено в
``tests/contract/test_memory_blocks_separation.py`` — здесь только правила строк.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from palatium_ai.domain.dialog.messages import Message
from palatium_ai.domain.memory.known_facts import BLOCK_HEADER, INFERRED_BLOCK_HEADER, render_fact_blocks
from palatium_ai.domain.memory.profile_facts import ProfileFact


def _fact(
    *,
    text: str = "Тебя зовут Геннадий",
    trust: str = "verified",
    origin: str = "user_hitl",
    slot: str | None = "user.preferred_name",
    value: str = "Геннадий",
    entry_key: str = "add-preferred-name",
) -> ProfileFact:
    return ProfileFact(
        entry_key=entry_key,
        slot=slot,  # type: ignore[arg-type]
        text=text,
        value=value,
        user_id="user-1",
        origin=origin,  # type: ignore[arg-type]
        trust=trust,  # type: ignore[arg-type]
        confidence=0.9,
        importance=0.8,
        valid_at=datetime(2026, 11, 18, tzinfo=UTC),
    )


def test_no_facts_means_no_block() -> None:
    """Пустой профиль не превращается в системное сообщение с одним заголовком."""
    assert render_fact_blocks((), locale="ru-RU") == ()


def test_block_is_a_system_message_with_memory_origin() -> None:
    (block,) = render_fact_blocks((_fact(),), locale="ru-RU")

    assert isinstance(block, Message)
    assert block.role == "system"
    assert block.origin == "memory_facts"
    assert block.content.startswith(BLOCK_HEADER)


def test_verified_fact_is_stated_without_a_hedge() -> None:
    (block,) = render_fact_blocks((_fact(),), locale="ru-RU")

    assert "- Тебя зовут Геннадий" in block.content
    assert "не подтверждено" not in block.content


def test_inferred_fact_is_marked_unconfirmed_and_headed_as_a_guess() -> None:
    """Неподтверждённое имя не должно читаться моделью как утверждение (ADR 0008)."""
    (block,) = render_fact_blocks(
        (_fact(text="Возможно, тебя зовут Гена", trust="inferred", origin="extract"),),
        locale="ru-RU",
    )

    assert block.origin == "memory_inferred"
    assert block.content.startswith(INFERRED_BLOCK_HEADER)
    assert "[не подтверждено]" in block.content


def test_mark_follows_the_session_locale() -> None:
    inferred = _fact(text="Maybe your name is Alex", trust="inferred", origin="extract")
    (block,) = render_fact_blocks((inferred,), locale="en-US")

    assert "[unconfirmed]" in block.content


def test_order_is_the_projection_order_not_a_second_ranking() -> None:
    facts = (
        _fact(text="Тебя зовут Геннадий", entry_key="a"),
        _fact(text="Отвечай на русском", slot="user.locale", value="ru-RU", entry_key="b"),
        _fact(text="Работаешь в Ромашке", slot="user.org", value="Ромашка", entry_key="c"),
    )

    (block,) = render_fact_blocks(facts, locale="ru-RU")

    body = block.content.splitlines()[1:]
    assert body == ["- Тебя зовут Геннадий", "- Отвечай на русском", "- Работаешь в Ромашке"]


def test_fact_without_text_is_skipped_not_rendered_as_an_empty_bullet() -> None:
    (block,) = render_fact_blocks((_fact(text="   "), _fact(text="Тебя зовут Гена", entry_key="b")), locale="ru-RU")

    assert block.content.count("- ") == 1


def test_fact_with_a_service_marker_is_skipped() -> None:
    """``<<<`` не проходит валидатор ``Message``: блок не должен падать на грязной строке."""
    assert render_fact_blocks((_fact(text="Имя <<<from contract>>>"),), locale="ru-RU") == ()


def test_block_never_describes_the_assistant() -> None:
    (block,) = render_fact_blocks((_fact(),), locale="ru-RU")

    assert "Palatium" not in block.content
    assert "ассистент" not in block.content.lower()


@pytest.mark.parametrize("locale", ("ru-RU", "en-US", "be-BY", "de-DE", ""))
def test_every_locale_renders_a_valid_message(locale: str) -> None:
    """Неизвестная локаль не должна ломать сборку: фолбэк решается одним владельцем (055)."""
    (block,) = render_fact_blocks((_fact(trust="inferred", origin="extract"),), locale=locale)

    assert block.content.startswith(INFERRED_BLOCK_HEADER)
