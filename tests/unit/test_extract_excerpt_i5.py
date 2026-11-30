# tests/unit/test_extract_excerpt_i5.py

"""Excerpt для memory_keeper собирается целыми репликами (SPEC-003 §5, I5).

Прежняя реализация делала ``window.as_prompt_block()[:12000]`` и ``combined[:12000]``:
два разреза посреди предложения. Из половины фразы извлекается факт, которого
пользователь не утверждал, — ровно та ошибка, которую I3/I7 запрещают на ответе и
которую нельзя допускать на входе в extract.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from palatium_ai.application.services.memory_extract import build_extract_excerpt
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow, attachment_ids_payload


def _turn(role: str, content: str, *, seq: int, payload: dict[str, object] | None = None) -> DialogTurn:
    return DialogTurn(
        id=uuid4(),
        thread_id="th-extract",
        role=role,  # type: ignore[arg-type]
        content=content,
        seq=seq,
        payload=payload,
        created_at=datetime.now(UTC),
    )


def _window(*turns: DialogTurn) -> DialogTurnWindow:
    return DialogTurnWindow(thread_id="th-extract", turns=turns, limit=8)


def test_excerpt_keeps_whole_turns_without_character_cut() -> None:
    long_turn = "меня зовут Геннадий. " + "деталь разговора " * 300
    excerpt = build_extract_excerpt(_window(_turn("user", long_turn, seq=0)))

    assert "меня зовут Геннадий" in excerpt
    assert "…" not in excerpt
    assert excerpt.endswith(("деталь разговора", "деталь разговора "))


def test_excerpt_drops_protocol_turns() -> None:
    excerpt = build_extract_excerpt(
        _window(
            _turn("user", "меня зовут Геннадий", seq=0),
            _turn("user", "<<<HITL_CHOICE_RESUME action_id=choice_1>>>", seq=1),
        )
    )
    assert "<<<" not in excerpt
    assert "Геннадий" in excerpt


def test_oversized_newest_turn_is_not_half_copied() -> None:
    huge = "К" * 20_000
    excerpt = build_extract_excerpt(_window(_turn("user", huge, seq=0)), max_chars=1_000)

    assert "К" * 20 not in excerpt
    assert "20000" in excerpt
    assert len(excerpt) < 1_000


def test_attachment_refs_are_whole_or_absent() -> None:
    attachment_id = uuid4()
    window = _window(
        _turn(
            "user",
            "посмотри заявку",
            seq=0,
            payload=attachment_ids_payload([attachment_id], attachment_names=["заявка.docx"]),
        )
    )
    excerpt = build_extract_excerpt(window)

    assert "[attachment_refs]" in excerpt
    assert str(attachment_id) in excerpt
    assert "заявка.docx" in excerpt


def test_attachment_refs_block_is_dropped_whole_when_it_does_not_fit() -> None:
    attachment_id = uuid4()
    window = _window(
        _turn(
            "user",
            "посмотри заявку",
            seq=0,
            payload=attachment_ids_payload([attachment_id], attachment_names=["заявка.docx"]),
        )
    )
    excerpt = build_extract_excerpt(window, max_chars=40)

    assert len(excerpt) <= 40
    assert excerpt.startswith("user: ")


def test_empty_window_gives_empty_excerpt() -> None:
    assert build_extract_excerpt(_window()) == ""
