# tests/unit/test_intent_prompt_elliptical_continuation.py

"""Elliptical spoken continuations with prior dialog stay social — not corpus search.

Class rule (055): has_prior_dialog + elliptical continuation («продолжай», «дальше»,
«твой ход», bare one-token move) → social_conversation / grounding=none. No scenario
phrase list (cities / named tokens). Continuity binds the referent from dialog.
"""

from __future__ import annotations

from pathlib import Path

_PROMPTS = (
    Path(__file__).resolve().parents[2] / "src" / "palatium_ai" / "application" / "agents" / "intent_classifier" / "prompts.py"
)


def test_elliptical_continuations_are_labeled_social() -> None:
    text = _PROMPTS.read_text(encoding="utf-8")
    for phrase in ("продолжай", "дальше", "твой ход", "мы это делали"):
        assert f'{{"text":"{phrase}","has_prior_dialog":true}}' in text
        idx = text.index(f'{{"text":"{phrase}","has_prior_dialog":true}}')
        window = text[idx : idx + 220]
        assert "social_conversation" in window
        assert 'grounding="none"' in window


def test_social_definition_covers_elliptical_class_without_scenario_hardcode() -> None:
    text = _PROMPTS.read_text(encoding="utf-8")
    social_start = text.index("- social_conversation:")
    next_kind = text.index("\n- identity_question:", social_start)
    social_block = text[social_start:next_kind]
    assert "elliptical continuation" in social_block
    assert "bare one-token" in social_block or "bare token" in social_block
    # Scenario hardcode must not reappear (055).
    assert "Астрахань" not in social_block
    assert "города" not in social_block
    assert 'grounding="none"' in social_block


def test_formatter_spoken_rule_is_activity_class_not_game_list() -> None:
    # Prompt Suite: spoken guidance moved out of the always-on base prompt into the
    # ``SPOKEN_MODULE`` (appended only for social_reply). The rule itself must not regress
    # into a named scenario list.
    from palatium_ai.application.agents.formatter.prompts import FORMATTER_SYSTEM_PROMPT, SPOKEN_MODULE

    assert "Ongoing shared activity" in SPOKEN_MODULE
    assert "Ongoing shared activity" not in FORMATTER_SYSTEM_PROMPT
    assert "Астрахань" not in SPOKEN_MODULE
    assert "города / cities" not in SPOKEN_MODULE


def test_continuity_prompt_binds_elliptical_not_named_game() -> None:
    path = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "palatium_ai"
        / "application"
        / "agents"
        / "context_enricher"
        / "continuation"
        / "prompts.py"
    )
    text = path.read_text(encoding="utf-8")
    assert "elliptical continuation" in text
    assert "NEVER new_topic when this turn is an elliptical continuation" in text
    assert "Астрахань" not in text
    assert "давай поиграем в города" not in text
    assert "города" not in text
