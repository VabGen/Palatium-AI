"""Bare echo of a short user token is a structural spoken defect."""

from __future__ import annotations

from palatium_ai.domain.policies.spoken_echo import SpokenEchoPolicy


def test_bare_city_echo_is_detected() -> None:
    assert SpokenEchoPolicy.is_bare_echo(user_text="Астрахань", answer="Астрахань.")
    assert SpokenEchoPolicy.is_bare_echo(user_text="Астрахань", answer="астрахань")


def test_different_next_move_is_not_echo() -> None:
    assert not SpokenEchoPolicy.is_bare_echo(user_text="Астрахань", answer="Новосибирск.")
    assert not SpokenEchoPolicy.is_bare_echo(user_text="Астрахань", answer="Отлично, теперь Новосибирск.")


def test_long_ask_or_answer_is_never_echo() -> None:
    ask = "о чём мы говорили в этом треде подробно"
    assert not SpokenEchoPolicy.is_bare_echo(user_text=ask, answer=ask)
    assert not SpokenEchoPolicy.is_bare_echo(
        user_text="Москва",
        answer="Мы обсудили несколько городов и правила последней буквы.",
    )


def test_lecture_instead_of_move_is_detected() -> None:
    lecture = (
        "В русском языке нет городов, названия которых начинались бы на мягкий знак. "
        "Это известная лингвистическая особенность, из-за которой в игре часто используют "
        "правило «буква не учитывается» или «пропускается ход», и дальше длинный текст."
    )
    assert SpokenEchoPolicy.is_lecture_instead_of_move(user_text="Астрахань", answer=lecture)
    assert SpokenEchoPolicy.needs_move_repair(user_text="Астрахань", answer=lecture)


def test_bare_echo_refusal_is_not_an_echo_of_the_ask() -> None:
    refusal = SpokenEchoPolicy.bare_echo_refusal_markdown()
    assert not SpokenEchoPolicy.is_bare_echo(user_text="Астрахань", answer=refusal)
    assert not SpokenEchoPolicy.needs_move_repair(user_text="Астрахань", answer=refusal)
    assert not SpokenEchoPolicy.is_lecture_instead_of_move(
        user_text="Астрахань", answer="Новосибирск."
    )
