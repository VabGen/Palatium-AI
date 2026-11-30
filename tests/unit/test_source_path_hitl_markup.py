# tests/unit/test_source_path_hitl_markup.py

"""V1/V3: the *deterministic* emit path must strip our protocol tags too.

S4 (2026-11-24) closed the LLM path: ``_extract_hitl`` mints ``actions[]`` and removes the
tag from the text, and the streaming preview never paints it. The rule was written as one
rule for both boundaries (``markdown_parser._extract_hitl`` comment: "one rule, both
boundaries — no quiet swap at ``result``").

Two 0-LLM paths never asked that rule:

* ``deterministic.document_from_source_content`` — the fast path and the terminal
  deterministic writer blockify a **worker draft** through ``gfm_source_blocks``, which is
  the GFM parser without the HITL pass. ``gfm_source_blocks('Итог: <hitl-action …/>')``
  returns the tag as paragraph text;
* ``answer_delta.emit_answer_deltas`` — the preview funnel for the same draft (worker early
  emit, cache, fast path, deterministic emit). It strips internal vocabulary and an
  untrusted envelope, but not ``<hitl-*>``, while the sibling funnel
  ``emit_fallback_prose`` (``stream_delta``) does strip it. So two funnels on the same
  screen disagree about the same notation.

Result today: a worker draft that echoes the tag grammar lands in the user's answer, and
``result`` keeps it while an LLM-formatted turn would have dropped it. That is our notation
shown as content (055) and a parser-dependent answer (050).

The fix belongs at the two boundaries, not in a prompt: the document choke point
(``document_from_source_content`` — the single builder for fallback and fast path) and the
preview funnel. Both already own "text that is not the user's own": fail-closed is free
there, and stripping at both keeps preview and document identical.
"""

from __future__ import annotations

from unittest.mock import patch

from palatium_ai.application.agents.formatter.answer_delta import emit_answer_deltas
from palatium_ai.application.agents.formatter.deterministic import document_from_source_content
from palatium_ai.application.agents.formatter.markdown_parser import markdown_to_content_document
from palatium_ai.application.services.turn_sse_bridge import TurnSseBridge
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan

#: A complete tag, as the Formatter model writes it (the worker can echo the grammar).
_TAG = '<hitl-action kind="confirm" label="Отправить" risk="low" />'

#: What only the tag grammar produces. The label text is asserted separately: the prose
#: around a removed tag must stay, the notation must not.
_TAG_MARKERS: tuple[str, ...] = ("<hitl", "hitl-", "/>")


def _task(*, capabilities: tuple[str, ...] = (), response_shape: str = "auto") -> FormatterInput:
    packet = ContextPacket(
        task_id="t-hitl-source",
        user_text="подготовь ответ",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="answer",
        requires_mcp=False,
        execution_plan=ToolExecutionPlan(strategy="reason_only", requires_tool_call=False, rationale="r"),
        context_summary="s",
        candidate_capabilities=capabilities,
        response_shape=response_shape,  # type: ignore[arg-type]
    )
    return FormatterInput(
        task_id="t-hitl-source",
        context_packet=packet,
        worker_summary="",
        response_locale="ru-RU",
    )


def _draft() -> str:
    return f"Итог: документ проверен.\n\n{_TAG}\n\nНужно ваше решение."


def _visible_lines(text: str) -> list[str]:
    """What a reader actually sees: non-empty lines, trimmed (blank runs are layout)."""
    return [line.strip() for line in text.splitlines() if line.strip()]


def _assert_no_tag_markup(painted: str) -> None:
    for marker in _TAG_MARKERS:
        assert marker not in painted, f"protocol markup {marker!r} painted: {painted!r}"


def _painted_preview(draft: str) -> str:
    bridge = TurnSseBridge()
    with patch(
        "palatium_ai.application.agents.formatter.answer_delta.get_turn_sse_bridge",
        return_value=bridge,
    ):
        emit_answer_deltas(draft)
    chunks: list[str] = []
    while not bridge.queue.empty():
        event = bridge.queue.get_nowait()
        if event.get("event") == "answer_delta":
            chunks.append(str(event.get("delta") or ""))
    return "".join(chunks)


# --- the document boundary -------------------------------------------------------


def test_a_worker_draft_with_a_protocol_tag_reaches_the_document_without_it() -> None:
    """The fast path and the terminal writer both build through this one function."""
    document = document_from_source_content(_draft(), task_input=_task())

    plain = document.plain_text()
    _assert_no_tag_markup(plain)
    assert "Итог: документ проверен." in plain
    assert "Нужно ваше решение." in plain
    # The tag was parsed as nothing here (this path mints no actions) — it is not content.
    assert document.actions == ()


def test_a_truncated_tag_at_the_draft_edge_is_removed_too() -> None:
    """A draft cut mid-attribute (stream cut, budget) carries the same notation."""
    draft = 'Текст ответа.\n\n<hitl-action kind="confirm" label="Отпр'

    plain = document_from_source_content(draft, task_input=_task()).plain_text()

    _assert_no_tag_markup(plain)
    assert "Текст ответа." in plain


def test_the_source_path_and_the_llm_path_agree_on_the_same_draft() -> None:
    """One rule, both boundaries (S4): the notation is not answer text anywhere."""
    draft = _draft()

    source_plain = document_from_source_content(draft, task_input=_task()).plain_text()
    llm_plain = markdown_to_content_document(draft, _task()).plain_text()

    _assert_no_tag_markup(llm_plain)
    _assert_no_tag_markup(source_plain)
    assert _visible_lines(source_plain) == _visible_lines(llm_plain)


# --- the preview funnel ----------------------------------------------------------


def test_a_worker_draft_with_a_protocol_tag_is_not_painted_in_the_preview() -> None:
    """``emit_answer_deltas`` is the funnel for cache, fast path and the worker draft."""
    painted = _painted_preview(_draft())

    _assert_no_tag_markup(painted)
    assert "Итог: документ проверен." in painted
    assert "Нужно ваше решение." in painted


def test_the_preview_and_the_document_show_the_same_lines() -> None:
    """V1: nothing appears in the preview that the document does not contain."""
    draft = _draft()

    painted = _painted_preview(draft)
    plain = document_from_source_content(draft, task_input=_task()).plain_text()

    assert _visible_lines(painted) == _visible_lines(plain)


# --- the documented decision -----------------------------------------------------


def test_a_sealed_verbatim_body_also_drops_the_protocol_tag() -> None:
    """A sealed extraction is shown as-is — but our protocol notation is not file content.

    I11 forbids inventing bytes and metadata; it does not require rendering a token that
    the system itself never shows. The LLM path already removes the tag from a sealed body
    (``_extract_hitl`` runs before blockifying), and a file that could mint a tag would be
    a worse leak than a removed token — so the rule is uniform, not path-dependent.
    """
    draft = f"Устав.\n\n{_TAG}\n\nПункт 2."
    task = _task(capabilities=("verbatim_extraction",))

    plain = document_from_source_content(draft, task_input=task).plain_text()

    _assert_no_tag_markup(plain)
    assert "Устав." in plain
    assert "Пункт 2." in plain
