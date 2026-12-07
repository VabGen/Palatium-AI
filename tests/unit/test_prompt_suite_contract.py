"""Prompt-suite contract: one owner per concern, and no dead instructions.

This wave (2026-12-04) moved presentation into the Formatter alone and removed the
instructions other prompts kept about layout. Each test below pins one of those seams,
because every one of them had already drifted once:

* the Researcher no longer advertises a ``kind`` field its wire schema rejects;
* the neutral ``answer`` kind exists and carries no lead icon;
* the spoken rules are a conditional tail, not a tax on document turns;
* the contextualizer knows that "продолжай" can follow a partial answer or a refusal;
* the critic judges the ask that was actually asked, and an evidence-backed refusal;
* the memory keeper stores facts in the user's language and leaves addressing to the
  profile;
* the ingestor clips at the chunker's own limit instead of a second hard-coded number.
"""

from __future__ import annotations

import inspect
import json

from palatium_ai.application.agents.context_enricher.continuation.prompts import (
    CONTEXTUALIZER_SYSTEM_PROMPT,
)
from palatium_ai.application.agents.critic.prompts import CRITIC_SYSTEM_PROMPT
from palatium_ai.application.agents.memory_keeper.prompts import MEMORY_KEEPER_SYSTEM_PROMPT
from palatium_ai.application.agents.researcher.prompts import RESEARCHER_SYSTEM_PROMPT
from palatium_ai.application.agents.text_ingestor.config import DEFAULT_MAX_CHUNK_CHARS
from palatium_ai.application.agents.text_ingestor.prompts import build_context_prefix_user_prompt
from palatium_ai.domain.agents.evidence import FINDING_KINDS
from palatium_ai.domain.agents.text_ingestor import TextChunk
from palatium_ai.domain.content import ContentDocument, HeadingBlock
from palatium_ai.domain.policies.presentation_icons import PresentationIconPolicy


def _document(kind: str) -> ContentDocument:
    return ContentDocument.model_validate(
        {
            "locale": "ru-RU",
            "blocks": [
                {"type": "heading", "level": 2, "text": "Раздел"},
                {"type": "paragraph", "text": "Текст."},
            ],
            "meta": {"confidence": 0.8, "kind": kind},
        },
    )


def test_plain_answer_kind_adds_no_lead_icon() -> None:
    """``answer`` is neutral: the boundary must not paint document chrome on it."""
    document = PresentationIconPolicy.enrich(_document("answer"))
    heading = next(block for block in document.blocks if isinstance(block, HeadingBlock))
    assert heading.icon is None


def test_document_analysis_kind_still_gets_its_lead_icon() -> None:
    """The counter-case: a classified answer keeps the kind icon (no over-pruning)."""
    document = PresentationIconPolicy.enrich(_document("analysis"))
    heading = next(block for block in document.blocks if isinstance(block, HeadingBlock))
    assert heading.icon == "search"


def test_researcher_prompt_matches_the_findings_wire_schema() -> None:
    """N1: the model is asked for exactly the fields the strict schema requires."""
    assert "RENDERING CONTRACT" not in RESEARCHER_SYSTEM_PROMPT
    assert '"claim"' in RESEARCHER_SYSTEM_PROMPT
    assert '"quote"' in RESEARCHER_SYSTEM_PROMPT
    assert '"kind"' in RESEARCHER_SYSTEM_PROMPT
    for kind in FINDING_KINDS:
        assert kind in RESEARCHER_SYSTEM_PROMPT
    # The uniqueness rule matches the deterministic quote check, not only the length cap.
    assert "extend the span until it is unique" in RESEARCHER_SYSTEM_PROMPT


def test_researcher_prompts_carry_no_test_fixture_latki() -> None:
    """F5: fixture specifics stay in regression tests, not in the prompt text."""
    from palatium_ai.application.agents.researcher import llm_research

    sources = (
        RESEARCHER_SYSTEM_PROMPT,
        inspect.getsource(llm_research._researcher_user_payload),
    )
    latki = (
        "Alfa LLC",
        "Поставщик/Покупатель",
        "дай текст",
        "extract the text",
        "полный текст",
        "возьми из БД и прочитай ещё раз",
        "в какой организации ты работаешь",
        "заключен/может/подлежат",
        "Паспорт договора",
        "Тип документа",
    )
    for source in sources:
        for latka in latki:
            assert latka not in source, f"test latka leaked into a prompt: {latka!r}"


def test_contextualizer_treats_continue_after_partial_or_refusal_as_answer() -> None:
    prompt = CONTEXTUALIZER_SYSTEM_PROMPT
    assert "PARTIAL or a REFUSAL" in prompt
    assert "A refusal is a prior turn, not an empty history" in prompt
    # The incident tag that dated the rule must not come back.
    assert "live 2026-12-01" not in prompt


def test_critic_closes_the_ask_and_checks_refusals_against_evidence() -> None:
    prompt = CRITIC_SYSTEM_PROMPT
    assert "Close the ask actually asked (user_text)" in prompt
    assert "a refusal is ungrounded" in prompt
    assert "A two-part ask" in prompt


def test_memory_keeper_stores_fact_text_in_the_user_language_and_skips_addressing() -> None:
    prompt = MEMORY_KEEPER_SYSTEM_PROMPT
    assert "Language of `text`: the language of the supporting user line" in prompt
    assert "Addressing belongs to the profile, not here" in prompt
    # The Russian example exercises the rule it states (an English-only set taught the bug).
    assert "Мне удобнее, чтобы отчёты приходили по пятницам" in prompt


def test_ingestor_clips_at_the_chunker_limit_not_a_second_constant() -> None:
    """A 1200-char chunk is normal for the default chunker; clipping it hid half the text."""
    body = "а" * (DEFAULT_MAX_CHUNK_CHARS - 100)
    prompt = build_context_prefix_user_prompt(
        document_title="Договор",
        chunks=(TextChunk(index=0, text=body, char_start=0, char_end=len(body)),),
        max_chunk_chars=DEFAULT_MAX_CHUNK_CHARS,
    )
    assert body in prompt
    assert "[…]" not in prompt


def test_ingestor_still_clips_a_chunk_that_exceeds_the_turn_limit() -> None:
    body = "б" * 40
    prompt = build_context_prefix_user_prompt(
        document_title=None,
        chunks=(TextChunk(index=0, text=body, char_start=0, char_end=len(body)),),
        max_chunk_chars=10,
    )
    assert "б" * 10 + " […]" in prompt


def test_schema_examples_stay_valid_json_with_the_answer_kind() -> None:
    """``answer`` is in the examples, so the enum and the few-shot cannot drift."""
    from palatium_ai.application.agents.formatter.prompts import SCHEMA_SHAPE_EXAMPLES

    kinds = {json.loads(snippet)["meta"]["kind"] for _, snippet in SCHEMA_SHAPE_EXAMPLES}
    assert "answer" in kinds
    assert kinds <= {"answer", "analysis", "guide", "report", "faq", "response", "letter", "memo", "recommendation"}
