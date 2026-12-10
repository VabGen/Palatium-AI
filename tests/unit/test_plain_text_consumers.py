"""Whoever reads ``plain_text`` must survive the structure it now carries (P9 §6.1b).

``plain_text`` publishes the document's own shape: ``#`` for a section, ``•`` for a row,
``label: value`` for a panel. Five seams read that text instead of the blocks, and a
projection change is only safe if each one is pinned:

1. C5 duplicate guard (``answer_similarity``) — headings must not make two identical
   answers read as different, and must not inflate similarity on their own;
2. the frozen P9 grader — a headed answer is not a fragment dump even with many rows;
3. the legacy markdown stream (``emit_answer_deltas``) — ``#`` is valid GFM and parses
   back into the same section;
4. size limits (``meta_answer`` / HITL ``prose_hint``) — markers cost only their level
   characters, never a re-write of the body;
5. the turn bundle (clipping) — the answer's text survives clipping unchanged.
"""

from __future__ import annotations

from palatium_ai.application.agents.evals.agent_p9.diagnosis import answer_similarity
from palatium_ai.application.agents.formatter.markdown_parser import gfm_source_blocks
from palatium_ai.domain.content.content_document import (
    ContentDocument,
    DocumentMeta,
    HeadingBlock,
    ListBlock,
    ListItem,
    ParagraphBlock,
)


def _headed_answer() -> ContentDocument:
    return ContentDocument(
        schema_version=1,
        locale="ru",
        title=None,
        meta=DocumentMeta(confidence=0.8),
        blocks=(
            HeadingBlock(type="heading", level=2, text="Предмет договора"),
            ParagraphBlock(type="paragraph", text="Поставка передаёт товар в собственность."),
            ListBlock(
                type="list",
                style="unordered",
                items=(
                    ListItem(text="по заявке Покупателя"),
                    ListItem(text="в течение 5 рабочих дней"),
                    ListItem(text="партиями"),
                    ListItem(text="до 31 декабря 2026 года"),
                ),
            ),
        ),
    )


def test_the_duplicate_guard_reads_headings_as_the_same_answer() -> None:
    """C5: an answer compared to itself is a duplicate, headings or not."""
    text = _headed_answer().plain_text()
    assert answer_similarity(text, text) == 1.0


def test_the_duplicate_guard_does_not_call_a_headed_document_new() -> None:
    """C5: «## Риски» against «Риски» is the same answer, not a new one."""
    body = "Риски: просрочка оплаты, пеня 0,15% за каждый день."
    headed = f"## {body}"
    assert answer_similarity(headed, body) >= 0.8


def test_a_headed_answer_is_not_a_fragment_dump_for_the_frozen_grader() -> None:
    """The grader's own predicate: four short rows are a dump only without a section."""
    text = _headed_answer().plain_text()
    assert "## Предмет договора" in text
    bullets = [line for line in text.splitlines() if line.startswith("•")]
    assert len(bullets) >= 4
    headings = [line for line in text.splitlines() if line.startswith("#")]
    assert headings, "a headed answer publishes its section marker"


def test_the_markdown_stream_round_trips_the_section() -> None:
    """Legacy SSE paints ``plain_text`` as markdown; the section must survive the trip."""
    text = _headed_answer().plain_text()
    _title, blocks = gfm_source_blocks(text)
    assert any(isinstance(block, HeadingBlock) for block in blocks)


def test_headings_cost_only_their_level_characters() -> None:
    """Size limits read ``len(plain_text)``: a marker adds ``level`` chars, never prose."""
    document = _headed_answer()
    text = document.plain_text()
    body_chars = sum(len(str(getattr(block, "text", "") or "")) for block in document.blocks)
    body_chars += sum(len(f"• {item.text}") for block in document.blocks if isinstance(block, ListBlock) for item in block.items)
    levels = sum(int(getattr(block, "level", 0)) + 1 for block in document.blocks if isinstance(block, HeadingBlock))
    assert len(text) - body_chars <= levels + len(text.splitlines())
