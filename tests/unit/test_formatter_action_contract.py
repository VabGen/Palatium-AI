"""Closed action enums live on the json_schema payload, not in prompt prose.

The old prompt listed ActionKind with a ``|``.join template and the model still
invented ``kind="action"``. json_schema strict mode is now the closed set.
"""

from __future__ import annotations

import json

from typing import get_args

import pytest

from pydantic import ValidationError

from palatium_ai.application.agents.formatter.prompts import (
    FORMATTER_SYSTEM_PROMPT,
    SPOKEN_MODULE,
    formatter_system_prompt,
)
from palatium_ai.domain.content import ActionKind, ActionSpec, ActionStyle, ContentDocument
from palatium_ai.infrastructure.llm.litellm_adapter import build_provider_response_format

#: The prompt this file used to guard against was an 11,625-char monolith. Each wave
#: that spends prompt space re-baselines the ceiling to today +5 % instead of "60 % of
#: the monolith": W6/W7 landed near 7.9k; kimi-answer-formatting added document_analysis
#: few-shot (2026-11-11). Guard still forbids a return to the 11.6k monolith.
#: Rebaseline 2026-11-16 after document_analysis few-shot + CTCO audit waves (~9918).
#: Rebaseline 2026-11-17 after the response_shape axis wave (~10,682 measured).
#: Rebaseline 2026-11-23 after Phase Voice (ADR 0020): social turns are composed by the
#: writer again, so the persona / behaviour few-shot returned to the prompt and the
#: greeting is no longer a template (~12,371 measured; ceiling = measured +5 %).
#: Rebaseline 2026-11-25 after T3 (D2/D3/D4): the icon policy now also states what the
#: boundary enforces and the shape rules are generated from the ``shape_rules`` registry
#: (~13,475 measured; ceiling = measured +5 %).
#: Rebaseline 2026-11-26: the social voice got a positive shape rule (answer, then stop;
#: no closing help-offer) plus three examples of different shapes, and the writer now
#: receives the ``phatic_opening`` thread fact (~14,782 measured; ceiling = measured +5 %).
#: Rebaseline 2026-12-04 (PR A, prompt suite): the Kimi answer anatomy landed (answer
#: first, closing line, block budget) and ``SPOKEN_MODULE`` moved out of the base prompt
#: into a conditional tail loaded only for ``social_reply`` (~10,800 measured; the
#: ceiling stays at the audited 15,521 so the freed budget is not silently re-spent).
_CEILING_CHARS = 15_521


def test_formatter_prompt_stays_below_the_documented_ceiling() -> None:
    """Few-shot examples are paid on every turn: growth past the ceiling is a decision."""
    assert len(FORMATTER_SYSTEM_PROMPT) <= _CEILING_CHARS


def test_formatter_prompt_keeps_transform_rule_for_shorten_rewrite() -> None:
    # Regression: "перепиши ответ короче" was answered as a file comparison because
    # the composer saw no explicit transform intent and pulled the thread topic (055).
    assert "transformation ∈ {expand, shorten, rewrite}" in FORMATTER_SYSTEM_PROMPT
    assert "compare files" in FORMATTER_SYSTEM_PROMPT


def test_spoken_module_is_a_conditional_tail_not_part_of_the_base_prompt() -> None:
    """The spoken rules cost ~650 tokens; a document turn must not pay for them.

    The base stays byte-identical across turns (prompt cache) and the module is the
    last thing in the prompt, so an ordinary turn pays only for what it can use.
    """
    assert "phatic_opening" in SPOKEN_MODULE
    assert "Greet only when it is `opening`" in SPOKEN_MODULE
    assert "phatic_opening" not in FORMATTER_SYSTEM_PROMPT
    assert formatter_system_prompt(spoken=False) == FORMATTER_SYSTEM_PROMPT
    assert formatter_system_prompt(spoken=True).endswith(SPOKEN_MODULE)


def test_formatter_prompt_keeps_behavior_and_drops_format_rules() -> None:
    # Security fence + the current GFM-era input marker and style hints stay; the legacy
    # JSON-prompt tokens (closed enums in prose, JSON-only output) must never come back.
    assert "<<<UNTRUSTED_TOOL_OUTPUT>>>" in FORMATTER_SYSTEM_PROMPT
    assert "<formatter_input>" in FORMATTER_SYSTEM_PROMPT
    assert "plain_text" in FORMATTER_SYSTEM_PROMPT
    assert "document_generation" in FORMATTER_SYSTEM_PROMPT
    assert "metrics_kv" not in FORMATTER_SYSTEM_PROMPT
    assert "choice_hitl" not in FORMATTER_SYSTEM_PROMPT
    assert "OUTPUT: ONLY one JSON" not in FORMATTER_SYSTEM_PROMPT
    assert "CLOSED enum" not in FORMATTER_SYSTEM_PROMPT


def test_prompt_states_answer_first_anatomy_on_both_paths() -> None:
    """The Kimi shape is one rule, not a style hint the model may skip."""
    from palatium_ai.application.agents.formatter.prompts import (
        ANSWER_FIRST_RULE,
        FORMATTER_SCHEMA_PROMPT,
    )

    for prompt in (FORMATTER_SYSTEM_PROMPT, FORMATTER_SCHEMA_PROMPT):
        assert ANSWER_FIRST_RULE in prompt
        assert "Sentence 1 answers the ask" in prompt
        assert "ONE closing line" in prompt
    # Short answers stay short: paragraphs only, no chrome.
    assert "paragraphs only: no headings, no lists" in ANSWER_FIRST_RULE


def test_prompts_are_free_of_emoji_pictographs() -> None:
    """A prompt that spells out an emoji teaches it; the ban is stated in words."""
    from palatium_ai.application.agents.formatter.prompts import FORMATTER_SCHEMA_PROMPT

    def has_emoji(text: str) -> bool:
        return any(0x1F000 <= ord(char) <= 0x1FAFF or 0x2600 <= ord(char) <= 0x27BF or ord(char) == 0xFE0F for char in text)

    for prompt in (FORMATTER_SYSTEM_PROMPT, FORMATTER_SCHEMA_PROMPT):
        assert not has_emoji(prompt)


def test_json_schema_payload_lists_every_action_enum() -> None:
    payload = build_provider_response_format("json_schema", ContentDocument)
    assert payload is not None
    encoded = json.dumps(payload["json_schema"]["schema"])
    assert payload["json_schema"]["strict"] is True
    assert payload["json_schema"]["name"] == "ContentDocument"
    for kind in get_args(ActionKind):
        assert f'"{kind}"' in encoded
    for style in get_args(ActionStyle):
        assert f'"{style}"' in encoded


def test_documented_kind_validates_and_the_invented_one_does_not() -> None:
    """The value the model invented is rejected; the documented ones are accepted."""
    assert ActionSpec.model_validate({"action_id": "a", "label": "A", "kind": "approve"}).kind == "approve"
    with pytest.raises(ValidationError):
        ActionSpec.model_validate({"action_id": "a", "label": "A", "kind": "action"})


def test_neutral_answer_kind_is_accepted_by_the_document_contract() -> None:
    """``answer`` is the neutral default (not "response", which means a letter reply)."""
    from palatium_ai.domain.content.content_document import DocumentKind

    assert "answer" in get_args(DocumentKind)
    document = ContentDocument.model_validate(
        {
            "locale": "ru-RU",
            "blocks": [{"type": "paragraph", "text": "Готово."}],
            "meta": {"confidence": 0.8, "kind": "answer"},
        },
    )
    assert document.meta.kind == "answer"
