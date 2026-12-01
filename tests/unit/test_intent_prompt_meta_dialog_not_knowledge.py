# tests/unit/test_intent_prompt_meta_dialog_not_knowledge.py

"""The Intent system prompt must not send «ты не помнишь?» to the knowledge corpus.

Live 2026-11-30: that ask hit ``search_knowledge`` on an empty ``knowledge.*`` and
answered with ``GroundingPolicy.empty_corpus_clarification``. The subject was the
assistant's hold on the dialog, not a document to retrieve (ADR 0020 / I7).
"""

from __future__ import annotations

from pathlib import Path

_PROMPTS = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "palatium_ai"
    / "application"
    / "agents"
    / "intent_classifier"
    / "prompts.py"
)


def test_meta_remember_asks_are_labeled_social_not_corpus_search() -> None:
    text = _PROMPTS.read_text(encoding="utf-8")
    assert "ты не помнишь?" in text
    assert "ты не помнишь контекст диалога?" in text
    # The live empty-corpus sentence must stay out of the Intent contract: routing
    # owns the class, the corpus copy must not be the answer path for meta-dialog.
    assert "в базе знаний пока нет" not in text
    # Examples pin social + grounding=none for the remember-meta class.
    assert '→ social_conversation, requires_mcp=false,' in text
    assert 'grounding="none"' in text
    # Dialog-history ask is the same class: dialog window, not the knowledge corpus.
    assert "покажи историю диалога" in text
    assert "platform.search_knowledge" in text
    hist_idx = text.index("покажи историю диалога")
    assert "social_conversation" in text[hist_idx : hist_idx + 220]
