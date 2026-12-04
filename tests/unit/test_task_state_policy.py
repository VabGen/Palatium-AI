"""TaskStatePolicy — user_goal session state (Agent-N P3)."""

from __future__ import annotations

from palatium_ai.domain.turn.task_state import TaskState, TaskStatePolicy


def test_mint_extracts_terms_and_requisite_subgoals() -> None:
    state = TaskStatePolicy.mint(thread_id="t1", user_text="какие реквизиты договора")
    assert state.user_goal == "какие реквизиты договора"
    assert any(term.startswith("реквизит") or term.startswith("договор") for term in state.key_terms)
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
