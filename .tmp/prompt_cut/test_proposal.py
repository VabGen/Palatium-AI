"""Acceptance test for the PROPOSAL file — runs without touching ``src/``.

Loads ``.tmp/prompt_cut/prompts_proposal.py`` under a throwaway module name and applies
the same assertions the product gate makes (token ceilings, pinned phrases, examples
share, example documents valid + shapes), so the reduction is proven, not asserted.

Run: uv run pytest .tmp/prompt_cut/test_proposal.py -q
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from palatium_ai.core.context.tokens import count_tokens
from palatium_ai.domain.content import ContentDocument

PROPOSAL = Path(__file__).resolve().parent / "prompts_proposal.py"
SCHEMA_CEILING = 4430
LEGACY_CEILING = 4024
EXAMPLES_SHARE_CEILING = 0.30
PINNED = (
    "Never truncate mid-tag",
    "one complete HTML file",
    "Split into HTML/CSS/JS only when teaching structure",
    "stitches those fences",
    "for Preview",
)
SHAPES = {
    "analysis_document": [
        "paragraph", "heading", "kv", "heading", "list", "heading", "callout", "heading", "list", "paragraph",
    ],
    "code_answer": ["paragraph", "code", "paragraph"],
    "empty_result": ["paragraph", "paragraph", "paragraph"],
}


def _load() -> object:
    spec = importlib.util.spec_from_file_location(
        "palatium_ai.application.agents.formatter._prompts_proposal_test",
        PROPOSAL,
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


MODULE = _load()


def test_schema_prompt_fits_the_unchanged_ceiling() -> None:
    assert count_tokens(MODULE.FORMATTER_SCHEMA_PROMPT) <= SCHEMA_CEILING


def test_legacy_prompt_fits_the_unchanged_ceiling() -> None:
    assert count_tokens(MODULE.FORMATTER_SYSTEM_PROMPT) <= LEGACY_CEILING


def test_pinned_phrases_survive() -> None:
    for phrase in PINNED:
        assert phrase in MODULE.FORMATTER_SCHEMA_PROMPT


def test_examples_do_not_outgrow_the_instructions() -> None:
    for prompt in (MODULE.FORMATTER_SCHEMA_PROMPT, MODULE.FORMATTER_SYSTEM_PROMPT):
        start = prompt.index("## EXAMPLES")
        tail = prompt[start + len("## EXAMPLES") :]
        end = tail.find("\n## ")
        block = tail if end < 0 else tail[:end]
        assert count_tokens(block) / count_tokens(prompt) <= EXAMPLES_SHARE_CEILING


@pytest.mark.parametrize(("label", "expected"), sorted(SHAPES.items()))
def test_example_still_teaches_the_pinned_shape(label: str, expected: list[str]) -> None:
    snippet = dict(MODULE.SCHEMA_SHAPE_EXAMPLES)[label]
    document = ContentDocument.model_validate(json.loads(snippet))
    assert [block.type for block in document.blocks] == expected


def test_analysis_example_stays_structure_dense() -> None:
    snippet = dict(MODULE.SCHEMA_SHAPE_EXAMPLES)["analysis_document"]
    document = ContentDocument.model_validate(json.loads(snippet))
    headings = [block for block in document.blocks if block.type == "heading"]
    by_text = {block.text: getattr(block, "icon", None) for block in headings}
    assert by_text.get("Заказчик") == "search"
    assert by_text.get("Требования") is None
    assert by_text.get("Риски") == "warning"
    assert by_text.get("Что сделать") == "check"
