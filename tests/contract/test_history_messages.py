# tests/contract/test_history_messages.py

"""Окно диалога → ``Message`` → блок промпта (SPEC-003 §5, I4/I5).

Контракт держит три свойства:

* **роль не назначается вызывающим кодом** (I4): реплика ``assistant`` становится
  ``Message(role="assistant", origin="history")``, реплика ``system`` — ``compaction``,
  и только ``user`` — ``user_typed``;
* **служебный протокол не проходит** (I4): реплика с ``<<<…>>>`` не превращается в
  сообщение вообще, а не «чистится» до правдоподобного текста;
* **текст не режется** (I5): при лимите реплика либо входит целиком, либо не входит,
  а не поместившаяся самая новая заменяется пометкой с измеренной длиной.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from palatium_ai.domain.dialog.history import history_messages, render_history_block
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow


def _turn(role: str, content: str, *, seq: int = 0) -> DialogTurn:
    return DialogTurn(
        id=uuid4(),
        thread_id="th-history",
        role=role,  # type: ignore[arg-type]
        content=content,
        seq=seq,
        created_at=datetime.now(UTC),
    )


def _window(*turns: DialogTurn) -> DialogTurnWindow:
    return DialogTurnWindow(thread_id="th-history", turns=turns, limit=12)


# --- роли и происхождение -------------------------------------------------------


def test_each_role_maps_to_its_own_origin() -> None:
    messages = history_messages(
        _window(
            _turn("user", "разбери файл", seq=0),
            _turn("assistant", "разбираю", seq=1),
            _turn("system", "[context_compacted] цель: разбор", seq=2),
        )
    )
    assert [(m.role, m.origin) for m in messages] == [
        ("user", "user_typed"),
        ("assistant", "history"),
        ("system", "compaction"),
    ]


def test_order_is_preserved() -> None:
    messages = history_messages(
        _window(
            _turn("user", "первый", seq=0),
            _turn("assistant", "второй", seq=1),
            _turn("user", "третий", seq=2),
        )
    )
    assert [m.content for m in messages] == ["первый", "второй", "третий"]


def test_empty_and_blank_turns_are_not_messages() -> None:
    messages = history_messages(
        _window(
            _turn("user", "   ", seq=0),
            _turn("assistant", "живая реплика", seq=1),
        )
    )
    assert [m.content for m in messages] == ["живая реплика"]
    assert render_history_block(()) == ""


# --- служебный протокол не становится речью пользователя (I4) ------------------


def test_protocol_marker_turn_is_dropped_not_cleaned() -> None:
    window = _window(
        _turn("user", "проанализируй договор", seq=0),
        _turn("user", "<<<HITL_CHOICE_RESUME kind=clarify action_id=choice_1>>>", seq=1),
        _turn("assistant", "готово", seq=2),
    )
    messages = history_messages(window)

    assert [m.content for m in messages] == ["проанализируй договор", "готово"]
    assert all("<<<" not in m.content for m in messages)
    assert "<<<" not in render_history_block(messages)


def test_marker_inside_a_longer_turn_drops_the_whole_turn() -> None:
    """«Подправленный» текст — уже не то, что сказал пользователь."""
    window = _window(
        _turn("user", "покажи отчёт <<<UNTRUSTED_HITL_LABEL kind=confirm>>>", seq=0),
        _turn("assistant", "отчёт во вложении", seq=1),
    )
    messages = history_messages(window)

    assert [m.content for m in messages] == ["отчёт во вложении"]


def test_hitl_resume_never_arrives_as_user_role() -> None:
    window = _window(
        _turn("user", "<<<HITL_CHOICE_RESUME action_id=choice_1>>>", seq=0),
        _turn("user", "ладно, тогда сделай коротко", seq=1),
    )
    messages = history_messages(window)

    assert [m.role for m in messages] == ["user"]
    assert messages[0].origin == "user_typed"


# --- коррекции применяет существующая политика ----------------------------------


def test_superseded_claim_does_not_reach_messages() -> None:
    window = _window(
        _turn("user", "Клиент — ORION-7", seq=0),
        _turn("assistant", "принял, клиент ORION-7", seq=1),
        _turn("user", "Клиент — VEGA-9", seq=2),
    )
    block = render_history_block(history_messages(window))

    assert "ORION-7" not in block
    assert "VEGA-9" in block


# --- бюджет: целые реплики, без резки посреди мысли (I5) -----------------------


def test_message_longer_than_budget_is_kept_whole_when_no_limit() -> None:
    long_text = "слово " * 4_000
    messages = history_messages(_window(_turn("user", long_text, seq=0)))

    assert messages[0].content == long_text
    assert "…" not in render_history_block(messages)


def test_budget_keeps_whole_newest_messages_and_drops_older_ones() -> None:
    window = _window(
        _turn("user", "старый-" + "a" * 300, seq=0),
        _turn("assistant", "средний-" + "b" * 300, seq=1),
        _turn("user", "новый-" + "c" * 300, seq=2),
    )
    block = render_history_block(history_messages(window), max_chars=700)

    assert len(block) <= 700
    assert "новый-" in block
    assert "старый-" not in block
    # Границы реплик целы: текстов старых ходов нет даже частично.
    assert "a" * 10 not in block


def test_newest_turn_that_alone_exceeds_budget_is_replaced_by_a_size_note() -> None:
    long_text = "д" * 5_000
    block = render_history_block(
        history_messages(_window(_turn("user", long_text, seq=0))),
        max_chars=1_000,
    )

    assert "д" * 10 not in block
    assert "5000" in block
    assert "симв." in block
    assert len(block) < 1_000


def test_budget_never_ends_a_line_with_an_ellipsis_it_invented() -> None:
    window = _window(*(_turn("user" if i % 2 == 0 else "assistant", f"реплика-{i}-" + "z" * 200, seq=i) for i in range(6)))
    block = render_history_block(history_messages(window), max_chars=900)

    assert len(block) <= 900
    assert not any(line.endswith("…") for line in block.splitlines())


def test_rendered_block_uses_role_prefixes() -> None:
    block = render_history_block(
        history_messages(
            _window(
                _turn("user", "привет", seq=0),
                _turn("assistant", "здравствуйте", seq=1),
            )
        )
    )
    assert block == "user: привет\nassistant: здравствуйте"


# --- подсказки памяти: факт о пользователе, а не его речь (I4) ------------------


def test_pins_arrive_as_system_facts_before_the_dialog() -> None:
    """Пин, выпавший из окна, — факт о пользователе; «user: …» означало бы, что он это сказал."""
    messages = history_messages(
        _window(_turn("user", "какой сегодня план?", seq=0)),
        pinned_user_texts=("меня зовут геннадий",),
    )

    assert [(m.role, m.origin) for m in messages] == [
        ("system", "memory_facts"),
        ("user", "user_typed"),
    ]
    assert messages[0].content == "меня зовут геннадий"


def test_pin_already_in_the_window_is_not_duplicated() -> None:
    messages = history_messages(
        _window(_turn("user", "меня зовут геннадий", seq=0)),
        pinned_user_texts=("меня зовут геннадий",),
    )

    assert [m.role for m in messages] == ["user"]
    assert sum(m.content.count("геннадий") for m in messages) == 1


def test_short_and_protocol_pins_are_not_messages() -> None:
    messages = history_messages(
        _window(_turn("user", "привет", seq=0)),
        pinned_user_texts=("ок", "<<<MEMORY_PIN kind=fact>>>"),
    )

    assert [m.content for m in messages] == ["привет"]


def test_superseded_pin_is_dropped_and_the_guard_is_a_system_message() -> None:
    messages = history_messages(
        _window(
            _turn("user", "Клиент — ORION-7", seq=0),
            _turn("user", "Клиент — VEGA-9", seq=1),
        ),
        pinned_user_texts=("Клиент — ORION-7", "Клиент — VEGA-9"),
    )

    assert messages[0].role == "system"
    assert messages[0].origin == "correction_guard"
    body = "\n".join(m.content for m in messages)
    assert "ORION-7" not in body
    assert "VEGA-9" in body


def test_pin_count_is_capped() -> None:
    messages = history_messages(
        _window(_turn("user", "привет", seq=0)),
        pinned_user_texts=("факт один", "факт два", "факт три"),
        max_pins=2,
    )

    facts = [m for m in messages if m.origin == "memory_facts"]
    assert [m.content for m in facts] == ["факт один", "факт два"]


def test_zero_pin_limit_adds_no_fact() -> None:
    messages = history_messages(
        _window(_turn("user", "привет", seq=0)),
        pinned_user_texts=("факт один",),
        max_pins=0,
    )

    assert [m.origin for m in messages] == ["user_typed"]
