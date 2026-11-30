# src/palatium_ai/application/agents/formatter/icon_sanitizer.py

"""Map / strip emoji in Formatter streams; keep <icon name="…"/> for the parser.

SSE preview keeps mapped ``<icon name="…"/>`` tokens so the FE can render
``TokenIcon`` during stream (Path C). Unmapped pictographs are dropped.
Incomplete trailing ``<icon…`` fragments are held across chunks.

LLM slips (``x=`` instead of ``name=``) are normalized to ``name=`` with a warning.
"""

from __future__ import annotations

import re

from typing import cast

from palatium_ai.core.logging import get_logger
from palatium_ai.core.logging.context import turn_id_var
from palatium_ai.domain.content.content_document import ICON_NAME_SET, IconToken

# The tag grammar lives in the domain: the parser, the stream boundary, the finished
# document and a profile value read from memory all obey one rule (050/055).
# Re-exported with ``X as X`` because the Formatter modules and their tests have always
# imported it from here — one definition, one import surface for this package.
# The grammar lives in ``domain/policies/hitl_markup.py``; see that module for why the
# attribute body accepts ``>`` inside a quoted value (C14 / F12).
from palatium_ai.domain.policies.hitl_markup import (
    HITL_ACTION_TAG_RE as HITL_ACTION_TAG_RE,
    HITL_CHOICE_TAG_RE as HITL_CHOICE_TAG_RE,
    hitl_markup_hold_cut as hitl_markup_hold_cut,
    incomplete_hitl_tail as _incomplete_hitl_tail,
    strip_hitl_document_payload as strip_hitl_document_payload,
    strip_hitl_markup as strip_hitl_markup,
    strip_hitl_markup_fields as strip_hitl_markup_fields,
)

logger = get_logger(__name__)

# Longest-first replacement order so composite pictographs win over single points.
EMOJI_TO_ICON: dict[str, IconToken] = {
    "⚠️": "warning",
    "⚠": "warning",
    "🛑": "danger",
    "⛔": "danger",
    "\u2139\ufe0f": "info",  # information source + VS16
    "\u2139": "info",
    "✅": "check",
    "❌": "x",
    "✓": "check",
    "📄": "document",
    "📃": "document",
    "📋": "list",
    "📁": "folder",
    "📂": "folder",
    "📌": "pin",
    "🔖": "bookmark",
    "🏷️": "tag",
    "🏷": "tag",
    "🔔": "notification",
    "❓": "question",
    "📷": "image",
    "🖼️": "image",
    "🖼": "image",
    "💻": "code",
    "🔗": "link",
    "📤": "upload",
    "📥": "download",
    "📍": "locate",
    "👤": "user",
    "🧑": "user",
    "👥": "users",
    "⏰": "clock",
    "🕐": "clock",
    "📊": "chart",
    "💰": "histogram",
    "⚙️": "settings",
    "⚙": "settings",
    "✨": "success",
    "🎉": "completed",
}

# Accept ``name=`` (canonical) and ``x=`` (LLM slip); always emit ``name=``.
_ICON_TOKEN_RE = re.compile(
    r'<icon\s+(?P<attr>name|x)\s*=\s*"(?P<name>[a-z_]+)"\s*/>',
    re.IGNORECASE,
)
#: One emoji *cluster*: a pictograph base, its variation selectors (VS15/VS16), ZWJ
#: joiners, skin-tone modifiers and any bases joined after them (C5 / F8).
#:
#: ``U+FE0F`` and ``U+200D`` are **not** global members: the same code points are part
#: of the letter in Malayalam (chillu), Sinhala and Devanagari (conjuncts) and a joining
#: hint in Arabic, so a global class deleted the script's joiners and changed the answer.
#: Here they only consume while attached to a pictograph, and a joiner left at the end of
#: a truncated cluster dies with the cluster instead of leaking as an orphan.
_EMOJI_BASE = "[\U0001f300-\U0001faff\U00002700-\U000027bf\U00002600-\U000026ff]"
_EMOJI_MODIFIER = "(?:\ufe0f|\u200d|\U0001f3fb-\U0001f3ff)"
#: Keycap sequences put VS16 and U+20E3 after an ASCII character, not a pictograph:
#: deleting only the modifiers would leave a stray digit instead of removing one emoji.
_KEYCAP = "[0-9#*]\ufe0f?\u20e3"
_EMOJI_RE = re.compile(
    f"(?:{_KEYCAP}|{_EMOJI_BASE}{_EMOJI_MODIFIER}*(?:{_EMOJI_BASE}{_EMOJI_MODIFIER}*)*)",
    flags=re.UNICODE,
)
# Incomplete ``<icon …`` may be up to ~len('<icon name="settings"/>') chars.
_MAX_EMOJI_TAIL = 4
_MAX_ICON_TAIL = 48
_ICON_OPEN = "<icon"


def normalize_icon_markup(text: str) -> str:
    """Rewrite ``<icon x="…"/>`` → ``<icon name="…"/>``; warn once per slip."""

    def _repl(match: re.Match[str]) -> str:
        attr = match.group("attr").lower()
        name = match.group("name").lower()
        if attr == "x":
            logger.warning(
                "icon_attr_x_normalized",
                icon_name=name,
                turn_id=turn_id_var.get(),
            )
        return f'<icon name="{name}"/>'

    return _ICON_TOKEN_RE.sub(_repl, text)


def split_stream_chunk(chunk: str, tail: str) -> tuple[str, str, str]:
    """Split one SSE chunk into preview text, parse-buffer text, and carry tail.

    Returns ``(preview_text, buffer_text, new_tail)``:
    - buffer: mapped emoji → ``<icon name="…"/>``; unmapped emoji removed
    - preview: emoji removed; complete ``<icon/>`` tokens kept for FE TokenIcon;
      complete ``<hitl-*>`` tags removed (protocol syntax, never progress — V1)
    - tail: incomplete trailing emoji, ``<icon…`` or ``<hitl-*…`` held for the next chunk
    """
    combined = f"{tail}{chunk}"
    if not combined:
        return "", "", ""

    body, new_tail = _split_incomplete_tail(combined)
    if not body:
        return "", "", new_tail

    buffer_text = _emoji_to_icon_tokens(body)
    # Preview keeps icon tokens (FE → TokenIcon); only unmapped emoji already gone.
    # The HITL tag stays in the buffer because the parser mints ``actions[]`` from it
    # and removes it from the text, so a preview that painted it would be replaced at
    # ``result`` — a guaranteed visible swap (V1).
    return strip_hitl_markup(buffer_text), buffer_text, new_tail


def flush_stream_tail(tail: str) -> tuple[str, str]:
    """Flush carry-over at end of stream → ``(preview_text, buffer_text)``."""
    if not tail:
        return "", ""
    buffer_text = _emoji_to_icon_tokens(tail)
    return strip_hitl_markup(buffer_text), buffer_text


def strip_icon_tokens(text: str) -> str:
    """Remove ``<icon name|x="…"/>`` tokens (parser / defense-in-depth)."""
    return _ICON_TOKEN_RE.sub("", text)


def strip_emoji(text: str) -> str:
    """Remove remaining pictographs from document text fields."""
    return _EMOJI_RE.sub("", text)


def coerce_icon_name(raw: str) -> IconToken | None:
    """Return a valid IconToken or None if ``raw`` is outside the allow-list."""
    name = raw.strip().lower()
    if name not in ICON_NAME_SET:
        return None
    return cast("IconToken", name)


def coerce_icon_fields(node: object) -> tuple[object, int]:
    """Blank icon names outside the UI registry; return ``(node, dropped)``.

    An icon is layout chrome: the client resolves the token through a closed registry
    and draws nothing for an unknown one, so a stray ``"icon": "document-check"`` must
    cost the icon — never the block, and never the whole schema-first turn (which
    falls back to the legacy contract when the document fails validation). Content is
    untouched; names are canonicalised to the allow-list spelling.

    Walks the payload because every block variant, list/step/kv item and ``actions[]``
    can carry the field — the union has no single owner for it (055).
    """
    if isinstance(node, dict):
        dropped = 0
        cleaned: dict[str, object] = {}
        for key, value in node.items():
            if key == "icon":
                coerced, lost = _coerce_icon_value(value)
                cleaned[key] = coerced
                dropped += lost
                continue
            nested, lost = coerce_icon_fields(value)
            cleaned[key] = nested
            dropped += lost
        return cleaned, dropped
    if isinstance(node, list):
        items: list[object] = []
        dropped = 0
        for item in node:
            nested, lost = coerce_icon_fields(item)
            items.append(nested)
            dropped += lost
        return items, dropped
    return node, 0


def _coerce_icon_value(value: object) -> tuple[object, int]:
    if not isinstance(value, str):
        return value, 0
    if not value.strip():
        return None, 0
    name = coerce_icon_name(value)
    return (None, 1) if name is None else (name, 0)


def sanitize_markdown_buffer(text: str) -> str:
    """Map emoji → icon tokens and drop unmapped pictographs (post-stream / one-shot)."""
    return _emoji_to_icon_tokens(text)


def count_icon_tokens(text: str) -> int:
    """Count icon tokens (either attribute form) remaining in ``text``."""
    return len(_ICON_TOKEN_RE.findall(normalize_icon_markup(text)))


def _emoji_to_icon_tokens(text: str) -> str:
    if not text:
        return ""
    out = normalize_icon_markup(text)
    for emoji in sorted(EMOJI_TO_ICON.keys(), key=len, reverse=True):
        icon = EMOJI_TO_ICON[emoji]
        out = out.replace(emoji, f'<icon name="{icon}"/>')
    return strip_emoji(out)


def _split_incomplete_tail(text: str) -> tuple[str, str]:
    """Hold trailing incomplete ``<hitl-*…``, emoji or ``<icon…`` across chunks."""
    # HITL first — they are longer and break server-side tag parsing if split.
    hitl_tail = _incomplete_hitl_tail(text)
    if hitl_tail is not None:
        cut = len(text) - len(hitl_tail)
        return text[:cut], hitl_tail

    icon_tail = _incomplete_icon_tail(text)
    if icon_tail is not None:
        cut = len(text) - len(icon_tail)
        return text[:cut], icon_tail

    if len(text) <= _MAX_EMOJI_TAIL and _EMOJI_RE.fullmatch(text):
        return "", text
    n = min(_MAX_EMOJI_TAIL, len(text))
    for k in range(n, 0, -1):
        suffix = text[-k:]
        # A cluster that stops mid-modifier (``⚠`` before its VS16, or ``👨‍`` before the
        # next base) matches here because a trailing modifier run is part of the cluster.
        # A script joiner does not: ``ന്‍`` has no pictograph base, so it stays in the
        # body instead of being carried and re-emitted (C5 / F8).
        if _EMOJI_RE.fullmatch(suffix):
            return text[:-k], suffix
    return text, ""


def _incomplete_icon_tail(text: str) -> str | None:
    """Return a trailing incomplete ``<icon…`` fragment, or None if complete / absent."""
    lower = text.lower()
    # Hold a bare prefix of ``<icon`` (e.g. ``<ic``) at end of chunk.
    for n in range(1, len(_ICON_OPEN)):
        if lower.endswith(_ICON_OPEN[:n]):
            return text[-n:]

    idx = lower.rfind(_ICON_OPEN)
    if idx < 0:
        return None
    fragment = text[idx:]
    if len(fragment) > _MAX_ICON_TAIL:
        return None
    # Complete self-closing tag already finished — do not hold.
    if _ICON_TOKEN_RE.search(fragment):
        return None
    # Closed with ``>`` but not ``/>`` — malformed; do not carry forever.
    if re.search(r"(?<!/)>", fragment):
        return None
    return fragment
