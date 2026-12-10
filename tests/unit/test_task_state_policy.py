"""TaskStatePolicy — user_goal session state (Agent-N P3)."""

from __future__ import annotations

from palatium_ai.domain.turn.task_state import USER_GOAL_MAX_CHARS, TaskState, TaskStatePolicy


def _long_ask() -> str:
    """Synthetic ask far beyond the goal contract (the 5k-char paste from the trace)."""
    body = "подготовь обзор публикации и выводы по ней " * 200
    text = body.strip()
    assert len(text) > USER_GOAL_MAX_CHARS
    return text


def test_mint_extracts_terms_and_requisite_subgoals() -> None:
    state = TaskStatePolicy.mint(thread_id="t1", user_text="какие реквизиты договора")
    assert state.user_goal == "какие реквизиты договора"
    assert any(term.startswith(("реквизит", "договор")) for term in state.key_terms)
    assert any(item.id == "bank" for item in state.subgoals)


def test_continue_shell_does_not_replace_goal() -> None:
    state = TaskStatePolicy.mint(thread_id="t1", user_text="какие реквизиты договора")
    next_state = TaskStatePolicy.apply_user_turn(state, thread_id="t1", user_text="продолжай")
    assert next_state.user_goal == state.user_goal
    assert TaskStatePolicy.is_continue_shell("а что по остальному")


def test_continue_shell_without_prior_goal_does_not_mint() -> None:
    """Regression: empty session + «продолжай» must not mint user_goal=продолжай."""
    state = TaskStatePolicy.apply_user_turn(None, thread_id="t1", user_text="продолжай")
    assert state.user_goal == ""
    assert not state.is_open


def test_short_clarification_merges_subgoal() -> None:
    state = TaskStatePolicy.mint(thread_id="t1", user_text="какие реквизиты договора с Ромашка")
    next_state = TaskStatePolicy.apply_user_turn(state, thread_id="t1", user_text="имею в виду банковские")
    assert next_state.user_goal == state.user_goal
    assert any("банковские" in item.text for item in next_state.subgoals)
    next2 = TaskStatePolicy.apply_user_turn(next_state, thread_id="t1", user_text="и срок оплаты тоже")
    assert next2.user_goal == state.user_goal
    assert any("срок" in item.text.casefold() for item in next2.subgoals)


def test_new_explicit_ask_replaces_goal() -> None:
    state = TaskStatePolicy.mint(thread_id="t1", user_text="какие реквизиты договора")
    next_state = TaskStatePolicy.apply_user_turn(
        state,
        thread_id="t1",
        user_text="есть ли в договоре условие о киберстраховании",
    )
    assert "киберстрах" in next_state.user_goal.casefold() or "кибер" in next_state.user_goal.casefold()


def test_short_self_identity_ask_starts_its_own_goal() -> None:
    """Seam 3b (P8 d13_roles/thread_files): «мои роли» is not a refine of the file goal.

    Merged as a clarification, the open document goal stayed in ``user_goal`` while the
    employee-card answer was correct — and the goal-topic verifier then revoked it.
    """
    state = TaskStatePolicy.mint(thread_id="t1", user_text="Прикладываю документы по сделке")
    for ask in ("мои роли", "мой отдел", "мои контакты", "кто я в СЭД?"):
        next_state = TaskStatePolicy.apply_user_turn(state, thread_id="t1", user_text=ask)
        assert next_state.user_goal == ask, ask
        assert not any("документ" in term.casefold() for term in next_state.key_terms), ask
        assert not next_state.subgoals, ask


def test_short_document_clarification_still_merges() -> None:
    """Control: a short *document* refine keeps the goal and its subgoal (unchanged)."""
    state = TaskStatePolicy.mint(thread_id="t1", user_text="какие реквизиты договора с Ромашка")
    next_state = TaskStatePolicy.apply_user_turn(state, thread_id="t1", user_text="имею в виду банковские")
    assert next_state.user_goal == state.user_goal
    assert any("банковские" in item.text for item in next_state.subgoals)


def test_continue_effective_text_lists_pending() -> None:
    state = TaskStatePolicy.mint(thread_id="t1", user_text="какие реквизиты договора")
    text = TaskStatePolicy.continue_effective_text(state, raw_ask="продолжай")
    assert text is not None
    assert "реквизит" in text.casefold()
    assert "незакрытые" in text.casefold()


def test_answer_holds_goal_lexical() -> None:
    state = TaskState(
        thread_id="t1",
        user_goal="какие реквизиты договора",
        key_terms=("реквизит", "сторон", "номер", "цена"),
    )
    assert TaskStatePolicy.answer_holds_goal("Реквизиты сторон и номер договора", state)
    assert not TaskStatePolicy.answer_holds_goal("Условия форс-мажора и расторжения", state)


def test_long_ask_is_clamped_not_rejected() -> None:
    """Regression (2026-12-07): a 5k-char ask raised ValidationError inside graph prep.

    ``user_goal`` has a contract ceiling; the policy must fit the ask into it instead of
    handing pydantic an over-long string, which killed the SSE turn with HTTP 500.
    """
    ask = _long_ask()
    state = TaskStatePolicy.mint(thread_id="t1", user_text=ask)
    assert state.is_open
    assert len(state.user_goal) <= USER_GOAL_MAX_CHARS
    assert ask.startswith(state.user_goal)
    # Clamped on a word boundary: the cut lands between words, never inside one.
    assert ask[len(state.user_goal)] == " "
    assert TaskState(thread_id="t1", user_goal=state.user_goal)


def test_long_ask_survives_apply_user_turn_and_keeps_continuation() -> None:
    """The crash site was ``apply_user_turn`` → ``mint``; the goal must stay usable after."""
    ask = _long_ask()
    state = TaskStatePolicy.apply_user_turn(None, thread_id="t1", user_text=ask)
    assert len(state.user_goal) <= USER_GOAL_MAX_CHARS
    next_state = TaskStatePolicy.apply_user_turn(state, thread_id="t1", user_text="продолжай")
    assert next_state.user_goal == state.user_goal
    assert TaskStatePolicy.continue_effective_text(next_state, raw_ask="продолжай") is not None


def test_long_ask_keeps_requisite_subgoals_marked_past_the_clamp() -> None:
    """Task kind is detected on the whole ask: «договор» may sit after the stored prefix."""
    ask = ("нейтральное вступление без ключевых слов " * 100) + "какие реквизиты договора"
    assert len(ask) > USER_GOAL_MAX_CHARS
    state = TaskStatePolicy.mint(thread_id="t1", user_text=ask)
    assert len(state.user_goal) <= USER_GOAL_MAX_CHARS
    assert "реквизит" not in state.user_goal.casefold()
    assert any(item.id == "bank" for item in state.subgoals)
