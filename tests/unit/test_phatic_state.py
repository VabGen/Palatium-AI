# tests/unit/test_phatic_state.py

"""X4: a greeting is state, not a constant — a greeted thread must not be greeted again."""

from __future__ import annotations

from typing import Any

from palatium_ai.application.agents.formatter.messages import localized_message
from palatium_ai.application.orchestration import writer
from palatium_ai.domain.memory.profile_facts import ProfileFact, ProfileProjection
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from palatium_ai.domain.policies.phatic import (
    CLAIMED_PRIOR_GREETING,
    OPENING,
    PRIOR_GREETING,
    REPEATS_KNOWN_NAME,
    REPEATS_UNCONFIRMED_NAME,
    PhaticOpening,
    claims_prior_greeting,
    decide_greeting,
    has_prior_greeting,
    restates_name,
)

_PRIOR_ANSWER = "Тебя зовут Гена."


def _greeting_templates() -> tuple[str, ...]:
    return tuple(
        text
        for lang in ("ru", "en")
        for key in ("budget_exhausted_greeting", "budget_exhausted_greeting_named")
        for text in (localized_message(lang, key),)
        if text
    )


def test_a_prior_greeting_is_recognised_in_the_thread() -> None:
    assert has_prior_greeting(("Здравствуйте! Я на связи.",), templates=_greeting_templates()) is True
    assert has_prior_greeting(("Здравствуйте, Гена! Я на связи.",), templates=_greeting_templates()) is True


def test_unrelated_answers_are_not_greetings() -> None:
    assert has_prior_greeting(("Тебя зовут Гена.",), templates=_greeting_templates()) is False


def test_the_user_can_state_that_the_greeting_already_happened() -> None:
    assert claims_prior_greeting("мы уже здоровались") is True
    assert claims_prior_greeting("Я уже здоровался с тобой") is True
    assert claims_prior_greeting("we already said hi") is True


def test_a_plain_greeting_is_not_a_claim_about_the_past() -> None:
    assert claims_prior_greeting("привет") is False
    assert claims_prior_greeting("здравствуйте") is False
    assert claims_prior_greeting("как дела?") is False


def _opening(
    *,
    user_text: str,
    prior: tuple[str, ...] = (),
    verified: str | None = None,
    unconfirmed: str | None = None,
    fact: str | None = None,
) -> PhaticOpening:
    return decide_greeting(
        user_text=user_text,
        prior_assistant_texts=prior,
        verified_name=verified,
        unconfirmed_name=unconfirmed,
        templates=_greeting_templates(),
        phatic_opening=fact,  # type: ignore[arg-type]
    )


def test_the_first_turn_opens_with_a_greeting() -> None:
    assert _opening(user_text="привет") == PhaticOpening(greet=True, reason=OPENING)


def test_a_greeted_thread_is_not_greeted_again() -> None:
    opening = _opening(user_text="привет", prior=("Здравствуйте! Я на связи.",))
    assert opening == PhaticOpening(greet=False, reason=PRIOR_GREETING)


def test_the_users_own_claim_suppresses_the_greeting() -> None:
    opening = _opening(user_text="мы уже здоровались", prior=("Тебя зовут Гена.",))
    assert opening == PhaticOpening(greet=False, reason=CLAIMED_PRIOR_GREETING)


def test_restating_the_verified_name_is_a_reply_not_an_opening() -> None:
    """S2b: «гена» after «Тебя зовут Гена.» answered the turn — it did not arrive."""
    for reply in ("гена", "Гена", "«Гена!»", "  гена  "):
        assert restates_name(reply, "Гена") is True, reply
    opening = _opening(user_text="гена", prior=(_PRIOR_ANSWER,), verified="Гена")
    assert opening == PhaticOpening(greet=False, reason=REPEATS_KNOWN_NAME)
    assert restates_name("гена?", "Гена") is False, "a question about the name is a real turn"
    assert restates_name("меня зовут гена", "Гена") is False, "a sentence is not a restatement"
    assert restates_name("гена", None) is False, "no held name — nothing to compare"


def test_restating_an_inferred_name_asks_for_confirmation() -> None:
    """ADR 0008: an inferred name may be asked about, never asserted — the ask advances."""
    opening = _opening(user_text="борис", prior=(_PRIOR_ANSWER,), unconfirmed="Борис")
    assert opening == PhaticOpening(greet=False, reason=REPEATS_UNCONFIRMED_NAME)


def test_a_verified_name_outranks_a_differently_inferred_one() -> None:
    opening = _opening(user_text="гена", prior=(_PRIOR_ANSWER,), verified="Гена", unconfirmed="Геннадий")
    assert opening.reason == REPEATS_KNOWN_NAME


def test_the_same_name_on_the_first_turn_is_still_an_opening() -> None:
    """A thread has no reply to answer before it has an answer."""
    assert restates_name("гена", "Гена") is True
    assert _opening(user_text="гена", verified="Гена") == PhaticOpening(greet=True, reason=OPENING)


def test_the_state_fact_recognises_a_greeting_the_model_composed() -> None:
    """State matrix ①: after our shipped template (the fallback path, no fact)."""
    assert _opening(user_text="привет", prior=("Здравствуйте! Я на связи.",)) == PhaticOpening(greet=False, reason=PRIOR_GREETING)


def test_the_state_fact_recognises_a_model_composed_greeting() -> None:
    """State matrix ②: «Привет! Рад тебя видеть.» is not our copy — the fact still knows it."""
    opening = _opening(user_text="привет", prior=("Привет! Рад тебя видеть.",), fact="prior")
    assert opening == PhaticOpening(greet=False, reason=PRIOR_GREETING)


def test_the_state_fact_closes_the_thread_after_a_name_answer() -> None:
    """State matrix ③: the previous answer was «Тебя зовут Гена.» — the thread is still open."""
    opening = _opening(user_text="привет", prior=(_PRIOR_ANSWER,), fact="prior", verified="Гена")
    assert opening == PhaticOpening(greet=False, reason=PRIOR_GREETING)


def test_the_user_claim_outranks_the_state_fact() -> None:
    """State matrix ④: «мы уже здоровались» is a typed reason, never a bare continuation."""
    opening = _opening(user_text="мы уже здоровались", prior=(_PRIOR_ANSWER,), fact="prior")
    assert opening == PhaticOpening(greet=False, reason=CLAIMED_PRIOR_GREETING)


def test_a_restated_name_outranks_the_state_fact() -> None:
    """The answer to a restated name is the acknowledgement, not the continuation line."""
    opening = _opening(user_text="гена", prior=(_PRIOR_ANSWER,), fact="prior", verified="Гена")
    assert opening.reason == REPEATS_KNOWN_NAME


def test_the_opening_fact_licenses_a_greeting_on_a_fresh_thread() -> None:
    assert _opening(user_text="привет", fact="opening") == PhaticOpening(greet=True, reason=OPENING)


def test_an_unknown_fact_falls_back_to_the_template_comparison() -> None:
    """A typo must not license a greeting: unknown values behave like 'no fact'."""
    assert _opening(user_text="привет", prior=("Здравствуйте! Я на связи.",), fact="prir") == PhaticOpening(
        greet=False, reason=PRIOR_GREETING
    )


def test_a_real_greeting_after_a_name_answer_still_greets() -> None:
    """Only the restated name is a reply; the user saying «привет» is still an opening."""
    opening = _opening(user_text="привет", prior=(_PRIOR_ANSWER,), verified="Гена")
    assert opening == PhaticOpening(greet=True, reason=OPENING)


def _profile(name: str, *, trust: str = "verified") -> ProfileProjection:
    return ProfileProjection(
        user_id="user-1",
        facts=(
            ProfileFact(
                entry_key="profile-name",
                slot="user.preferred_name",
                kind="fact",
                text=f"Имя: {name}",
                value=name,
                user_id="user-1",
                origin="user_hitl",
                trust=trust,  # type: ignore[arg-type]
            ),
        ),
    )


def _state(*, user_text: str, prior: str | None = None, fact: str | None = None) -> dict[str, Any]:
    turns: tuple[DialogTurn, ...] = ()
    if prior is not None:
        turns = (
            DialogTurn(thread_id="th", role="user", content="как меня зовут?"),
            DialogTurn(thread_id="th", role="assistant", content=prior),
        )
    state: dict[str, Any] = {
        "task_id": "task-1",
        "thread_id": "th",
        "user_text": user_text,
        "response_locale": "ru-RU",
        "dialog_window": DialogTurnWindow(thread_id="th", turns=turns),
    }
    if fact is not None:
        state["phatic_opening"] = fact
    return state


def test_the_writer_acknowledges_a_restated_verified_name() -> None:
    """The renderer wires the decision: no greeting, no model, no capability card either."""
    result = writer.render_social_greeting(  # type: ignore[arg-type]
        _state(user_text="гена", prior=_PRIOR_ANSWER),
        profile=_profile("Гена"),
    )

    assert result is not None
    assert result.output is not None
    text = result.output.plain_text()
    assert text == "Помню, тебя зовут Гена. Что нужно сделать?"
    assert "Здравствуйте" not in text
    assert result.status == "success"


def test_the_writer_asks_to_confirm_a_restated_inferred_name() -> None:
    result = writer.render_social_greeting(  # type: ignore[arg-type]
        _state(user_text="борис", prior=_PRIOR_ANSWER),
        profile=_profile("Борис", trust="inferred"),
    )

    assert result is not None
    assert result.output is not None
    text = result.output.plain_text()
    assert text.startswith("Как к тебе обращаться?")
    assert "Борис" in text
    assert "Тебя зовут Борис" not in text, "an inferred name is never asserted"
    assert "Здравствуйте" not in text


def test_the_writer_answers_a_prior_greeting_with_a_line_not_a_capability_dump() -> None:
    """A social turn past the opening owes a line; the capability card belongs to the ask.

    Live defect (2026-11-23): «как у тебя дела» was answered with «Могу помочь так:» and four
    bullets. The card is still shipped for «что ты умеешь?» (``capability_discovery``).
    """
    result = writer.render_social_greeting(  # type: ignore[arg-type]
        _state(user_text="привет", prior="Здравствуйте! Я на связи."),
    )

    assert result is not None
    assert result.output is not None
    text = result.output.plain_text()
    assert text == "Я на связи."
    assert "Могу помочь так:" not in text
    assert "Здравствуйте" not in text


def test_the_state_fact_keeps_a_thread_with_a_composed_answer_from_greeting_again() -> None:
    """The wording check cannot see a composed answer; the turn's fact can.

    Live 2026-11-26: turn 1 answered «Тебя зовут Гена.»/«Привет! Я на связи.», turn 2 said
    «привет» and the template path greeted again. The renderer must read ``phatic_opening``.
    """
    from palatium_ai.application.i18n import catalog_template

    result = writer.render_social_greeting(  # type: ignore[arg-type]
        _state(user_text="привет", prior=_PRIOR_ANSWER, fact="prior"),
    )

    assert result is not None
    assert result.output is not None
    text = result.output.plain_text()
    assert text == catalog_template("ru", "social_continuation")
    assert "Здравствуйте" not in text
    assert "Привет" not in text


def test_the_template_answers_in_the_users_own_register() -> None:
    """Live 2026-11-30: «привет» was answered «Здравствуйте! Я на связи.».

    ``TurnState`` records only *evidence* (second-person pronouns), and a greeting carries
    none, so ``unset`` fell through to the catalog's ``*[formal]`` variant. The template
    must mirror the user's own register instead of greeting informally-arrived users with
    «Здравствуйте».
    """
    result = writer.render_social_greeting(_state(user_text="привет"))  # type: ignore[arg-type]

    assert result is not None
    assert result.output is not None
    assert result.output.plain_text().startswith("Привет!")
    assert "Здравствуйте" not in result.output.plain_text()


def test_a_formal_user_is_answered_formally() -> None:
    """The mirror is not a blanket informal default: «вы» in the ask still wins."""
    result = writer.render_social_greeting(  # type: ignore[arg-type]
        _state(user_text="здравствуйте, как у вас дела?"),
    )

    assert result is not None
    assert result.output is not None
    assert result.output.plain_text().startswith("Здравствуйте!")
