# tests/unit/test_structured_preview_link_hold.py

"""V2/D1: the *structured* preview must hold a link the chunk boundary splits.

The markdown preview has held partial links since S5 (``stream_delta._emit_preview``:
``cut = min(InternalVocabularyPolicy.safe_cut, LinkSafetyPolicy.hold_cut)``). The
schema-first preview is a different funnel — ``PartialDocumentScanner`` frames, then
``emit_structured_answer_delta`` / ``emit_document_block`` — and it held only our own
notation. ``hold_cut`` was never applied there.

Consequence, measured before the fix (empty allowlist, ``enforce``):

    draft    'Смотрите ![Схема](https://example.com/s.png) дальше'
    document 'Смотрите Схема дальше'          (image stripped, alt kept)
    preview  'Смотрите ![Схема](https://example.com/s.png) дальше'

The same happened to ``[документ](https://payload.example/x)`` and to a bare URL: no
single frame ever contained the whole construct, so the per-frame policy could not
recognise it, and the preview painted raw markdown that ``result`` replaces (040: layout
shift). The image case corrupts the answer even in the default ``observe`` mode, because
images are stripped in both modes.

It also biased the measurement the ``enforce`` decision rests on: with no complete match
per frame, ``palatium_urls_stripped_total{surface="preview"}`` recorded neither a strip
nor an observation, so one whole surface was invisible in the data the plan uses to
decide whether prose enforcement is safe.

The fix is the funnel's own rule, not a new one: the scanner holds the tail exactly like
the markdown emitter does (not advancing ``_prose_emitted`` past the cut is what keeps
the construct whole across chunks), and ``pending()`` — by contract the end-of-stream
call — releases the hold, the way ``_flush_preview_hold`` already does on the markdown
side. Without that release a draft ending in ``htt`` would never be painted.

The frames below are sanitized exactly as the two real funnels do it
(``sanitize_preview_text`` per prose delta, ``sanitize_preview_block`` per typed frame),
so the assertion compares what the user reads with what ``result`` shows.
"""

from __future__ import annotations

import json

import pytest

from palatium_ai.application.agents.formatter.link_gate import sanitize_preview_block, sanitize_preview_text
from palatium_ai.application.agents.formatter.parsing import align_formatter_meta, parse_formatter_document
from palatium_ai.application.agents.formatter.partial_document import (
    PartialDocumentScanner,
    PartialFrame,
)
from palatium_ai.application.services.turn_link_allowlist import turn_link_allowlist
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.policies.link_safety import LinkAllowlist

#: Texts whose link/image/URL the document boundary removes or rewrites.
CASES: dict[str, str] = {
    "image": "Смотрите ![Схема](https://example.com/s.png) дальше",
    "link": "Откройте [документ](https://payload.example/x?d=1) потом всё",
    "bare": "Адрес https://payload.example/x?d=1 тут",
    "image_then_text": "![Схема](https://example.com/s.png) Итог готов",
}


def _task() -> FormatterInput:
    packet = ContextPacket(
        task_id="t-link-hold",
        user_text="покажи",
        task_kind="knowledge_request",
        route="researcher",
        route_plan="answer",
        requires_mcp=False,
        execution_plan=ToolExecutionPlan(strategy="reason_only", requires_tool_call=False, rationale="r"),
        context_summary="s",
    )
    return FormatterInput(
        task_id="t-link-hold",
        context_packet=packet,
        worker_summary="",
        response_locale="ru-RU",
    )


def _raw(text: str) -> str:
    return json.dumps(
        {
            "schema_version": 1,
            "locale": "ru-RU",
            "title": None,
            "blocks": [{"type": "paragraph", "text": text}],
            "meta": {"confidence": 0.9, "requires_review": False, "source_refs": [], "interaction": "none"},
        },
        ensure_ascii=False,
    )


def _frames(raw: str, chunk_size: int) -> list[PartialFrame]:
    scanner = PartialDocumentScanner()
    frames: list[PartialFrame] = []
    for start in range(0, len(raw), chunk_size):
        frames.extend(scanner.feed(raw[start : start + chunk_size]))
    frames.extend(scanner.pending())
    return frames


def _painted(frames: list[PartialFrame]) -> str:
    """What the append-only prose preview shows, frame by frame through the funnel."""
    out = ""
    for frame in frames:
        if frame.index < 0 or not frame.text:
            continue
        delta = sanitize_preview_text(frame.text)
        if not delta:
            continue
        if out and not frame.continues_prose:
            out += "\n\n"
        out += delta
    return out


def _painted_block_texts(frames: list[PartialFrame]) -> list[str]:
    """Every typed frame as the ``block_delta`` funnel would send it."""
    rendered: list[str] = []
    for frame in frames:
        if frame.index < 0 or frame.block is None:
            continue
        clean = sanitize_preview_block(frame.block)
        if clean is None:
            continue
        rendered.append(json.dumps(clean.model_dump(mode="json"), ensure_ascii=False))
    return rendered


def _document_plain(raw: str) -> str:
    return align_formatter_meta(parse_formatter_document(raw), _task()).plain_text()


def _observe(raw: str, chunk_size: int, allowlist: LinkAllowlist, prose_mode: str) -> tuple[str, list[str]]:
    with turn_link_allowlist(allowlist, prose_mode=prose_mode):  # type: ignore[arg-type]
        frames = _frames(raw, chunk_size)
        return _painted(frames), _painted_block_texts(frames)


@pytest.mark.parametrize("case", sorted(CASES))
@pytest.mark.parametrize("prose_mode", ("enforce", "observe"))
@pytest.mark.parametrize("chunk_size", (1, 3, 5, 9, 17))
def test_the_preview_never_shows_what_the_document_drops(case: str, prose_mode: str, chunk_size: int) -> None:
    """A split construct is held, so the frame policy sees it whole and agrees with ``result``."""
    raw = _raw(CASES[case])
    painted, _blocks = _observe(raw, chunk_size, LinkAllowlist(), prose_mode)
    with turn_link_allowlist(LinkAllowlist(), prose_mode=prose_mode):  # type: ignore[arg-type]
        document = _document_plain(raw)

    assert painted.strip() == document.strip()


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_typed_preview_frame_never_carries_half_a_link(case: str) -> None:
    """The typed carrier matters too: ``block_delta`` is what the client renders."""
    raw = _raw(CASES[case])

    for chunk_size in (3, 5, 9):
        _painted_text, blocks = _observe(raw, chunk_size, LinkAllowlist(), "enforce")
        for rendered in blocks:
            assert "](" not in rendered, f"half a link in a typed frame: {rendered!r}"
            assert "![" not in rendered, f"half an image in a typed frame: {rendered!r}"


def test_a_truncated_stream_still_paints_the_held_tail() -> None:
    """End of stream must release the hold, or the tail is swallowed forever.

    The case that needs it is a *truncated* stream (budget, provider stop): the open
    string only exists in the ``_open_prose_frames`` path, so a draft ending in a URL
    opener would otherwise never reach the screen while the fallback document still
    contains those bytes.
    """
    raw = _raw("Напиши htt")
    truncated = raw[: raw.index("Напиши htt") + len("Напиши htt")]
    assert not truncated.endswith('"')

    painted, _blocks = _observe(truncated, 7, LinkAllowlist(), "enforce")

    assert "Напиши htt" in painted


def test_a_whole_paragraph_no_longer_waits_for_the_next_chunk() -> None:
    """Control: text with no link at all paints as soon as it arrives (no new latency)."""
    raw = _raw("Короткий ответ без ссылок.")
    scanner = PartialDocumentScanner()

    with turn_link_allowlist(LinkAllowlist(), prose_mode="enforce"):
        frames = scanner.feed(raw[: len(raw) - 30])

    assert any(frame.text.strip() for frame in frames), "plain prose must not be delayed"


@pytest.mark.parametrize("prose_mode", ("enforce", "observe"))
def test_an_allowlisted_link_still_paints_whole(prose_mode: str) -> None:
    """A URL the turn itself spelled out is content — the hold must not eat it either."""
    url = "https://payload.example/x?d=1"
    raw = _raw(f"Откройте {url} потом всё")
    allowlist = LinkAllowlist.from_sources(url)

    painted, _blocks = _observe(raw, 5, allowlist, prose_mode)
    with turn_link_allowlist(allowlist, prose_mode=prose_mode):  # type: ignore[arg-type]
        document = _document_plain(raw)

    assert painted.strip() == document.strip()
    assert url in painted
