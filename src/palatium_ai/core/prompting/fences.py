# src/palatium_ai/core/prompting/fences.py

"""The one grammar for untrusted-content envelopes (MASTER_PLAN S1).

Every fence the platform wraps around low-trust text — tool/MCP output, transcripts,
document chunks and titles, HITL labels, attachment notices — is defined here and
only here. Before S1 the same delimiters were re-typed in ten modules, so a payload
could close an envelope in one path and not in another, and a fix to one copy could
not reach the others (055: one rule, one source).

Why the grammar is ASCII-only: a forged token needs the literal ``<<<`` opener.
The scanner folds compatibility forms (fullwidth brackets and their kin) for
*matching*, but nothing on a prompt path normalises them back into an opener — so
escaping every run of two or more ``<`` in the body is sufficient to make a forged
envelope impossible, and it is the only place a body could join the protocol.
Escaping ``>>>`` is deliberately *not* done: the close marker also begins with
``<<<``, while ``>>>`` alone is ordinary text (C++ ``vector<vector<int>>>``, nested
Markdown quotes) and rewriting it would corrupt the payload without closing anything.

Bodies are escaped, headers are validated. An attribute value may not contain
``>``, ``<`` or a newline, because that is what would end the header line early;
the value charset is per kind (``source=`` keeps the historical token charset so
existing artifact bytes do not change).
"""

from __future__ import annotations

import re
import unicodedata

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Literal, cast

from palatium_ai.core.security.prompt_injection import strip_default_ignorables

FenceKind = Literal[
    "tool_output",
    "transcript",
    "document_chunk",
    "document_title",
    "hitl_label",
    "hitl_resume",
    "attachment",
]
"""Closed set of envelope kinds. Adding one means adding a spec below."""

_AttrStyle = Literal["equals", "colon"]


@dataclass(frozen=True, slots=True)
class FenceSpec:
    """Grammar of one envelope: names, required attributes, header terminator."""

    kind: FenceKind
    open_name: str
    close_name: str
    #: Attributes rendered in this order, and required by the strict parser.
    attrs: tuple[str, ...] = ()
    #: ``equals`` renders ``key=value``; ``colon`` renders the value right after the name.
    attr_style: _AttrStyle = "equals"
    #: Header terminator. ``""`` for a fence whose header ends with the newline
    #: (``<<<UNTRUSTED_HITL_LABEL``), which is the layout agents already received.
    header_sep: str = ">>>"
    #: ``True`` for a header-only envelope (no body, no close marker).
    header_only: bool = False

    @property
    def open_mark(self) -> str:
        """Header prefix without attributes — the literal the body must never contain."""
        return "<<<" + self.open_name


_FENCE_SPECS: tuple[FenceSpec, ...] = (
    FenceSpec(
        kind="tool_output",
        open_name="UNTRUSTED_TOOL_OUTPUT",
        close_name="END_UNTRUSTED_TOOL_OUTPUT",
        attrs=("source",),
    ),
    FenceSpec(kind="transcript", open_name="UNTRUSTED_TRANSCRIPT", close_name="END_UNTRUSTED_TRANSCRIPT"),
    FenceSpec(
        kind="document_chunk",
        open_name="UNTRUSTED_DOCUMENT_CHUNK",
        close_name="END_UNTRUSTED_DOCUMENT_CHUNK",
        attrs=("index",),
    ),
    FenceSpec(
        kind="document_title",
        open_name="UNTRUSTED_DOCUMENT_TITLE",
        close_name="END_UNTRUSTED_DOCUMENT_TITLE",
    ),
    FenceSpec(
        kind="hitl_label",
        open_name="UNTRUSTED_HITL_LABEL",
        close_name="END_UNTRUSTED_HITL_LABEL",
        header_sep="",
    ),
    FenceSpec(
        kind="hitl_resume",
        open_name="HITL_CHOICE_RESUME",
        close_name="",
        attrs=("kind", "action_id", "option_kind"),
        header_only=True,
    ),
    # Inner notice marker, always nested inside a ``tool_output`` fence: the name is
    # free text (a user filename), not a routing token.
    FenceSpec(
        kind="attachment",
        open_name="ATTACHMENT:",
        close_name="END_ATTACHMENT",
        attrs=("name",),
        attr_style="colon",
    ),
)

FENCE_SPECS: Mapping[FenceKind, FenceSpec] = {spec.kind: spec for spec in _FENCE_SPECS}

#: Header-only envelopes are plumbing *lines* (a routing token, no body). For a
#: human-facing emit the whole line goes, header and newline included.
_HEADER_ONLY_LINE: Mapping[FenceKind, re.Pattern[str]] = {
    spec.kind: re.compile(rf"^{re.escape(spec.open_mark)}[^\n]*?>>>[ \t]*(?:\n|$)", re.MULTILINE)
    for spec in _FENCE_SPECS
    if spec.header_only
}

#: Prefix of every internal-protocol envelope. A dialog replica carrying it is
#: plumbing, never speech (I4); history sanitation deletes such a turn whole. It lives
#: here with the grammar so a new envelope kind cannot leave the detectors behind.
SERVICE_MARKER = "<<<"

#: Characters that only *look* like the ASCII delimiters. Mapped before escaping so a
#: typographic or fullwidth bracket cannot be normalised into an opener downstream.
_ANGLE_LOOKALIKES = str.maketrans(
    {
        "\uff1c": "<",  # FULLWIDTH LESS-THAN SIGN
        "\ufe64": "<",  # SMALL LESS-THAN SIGN
        "\u3008": "<",  # CJK ANGLE BRACKET
        "\u2039": "<",  # SINGLE LEFT-POINTING ANGLE QUOTATION MARK
        "\uff1e": ">",
        "\ufe65": ">",
        "\u3009": ">",
        "\u203a": ">",
    }
)

_LT_RUN = re.compile(r"<<+")
#: An opener needs a contiguous ``<<<``; a document-level breaker may keep ``<<``
#: (C++ ``a << b``, shell heredocs) and break only the run that could form a token.
_TOKEN_RUN = re.compile(r"<<<+")
#: Charset an attribute value keeps verbatim; everything else in a token attribute
#: becomes ``_``. Identical to the historical ``source=`` sanitiser, so the bytes of
#: existing artifacts do not change.
_TOKEN_ATTR_SAFE = frozenset("._:-")
#: What may never appear in any attribute value: it would end the header line early.
_HEADER_BREAKERS = str.maketrans({">": "_", "<": "_", "\n": "_", "\r": "_"})


def spec_for(kind: str) -> FenceSpec:
    """Spec for ``kind``; an unknown kind is a programming error, not a payload problem."""
    spec = FENCE_SPECS.get(cast("FenceKind", kind))
    if spec is None:
        msg = f"unknown fence kind {kind!r}; known: {', '.join(sorted(FENCE_SPECS))}"
        raise ValueError(msg)
    return spec


def header_prefix(kind: FenceKind) -> str:
    """Header beginning without attributes (``<<<UNTRUSTED_TOOL_OUTPUT``)."""
    return spec_for(kind).open_mark


def close_marker(kind: FenceKind) -> str:
    """Close marker (``<<<END_UNTRUSTED_TOOL_OUTPUT>>>``); empty for a header-only kind."""
    spec = spec_for(kind)
    if not spec.close_name:
        msg = f"fence kind {kind!r} has no close marker"
        raise ValueError(msg)
    return f"<<<{spec.close_name}>>>"


def contains_envelope_marker(text: str | None) -> bool:
    """True when ``text`` carries a token that can *open* an envelope.

    The single owner of "what is a marker" for guards that **drop** text (a fact, a note,
    a profile value, a stated name). A wrong answer here either lets plumbing into a
    prompt or deletes the user's own words, so the rule is derived from the grammar and
    not from caution:

    * an envelope needs a contiguous ``<<<`` (:data:`SERVICE_MARKER`). Nothing else opens
      one, and ``Message`` / ``HistorySanitationPolicy`` reject exactly this token;
    * ``>>>`` is **not** a marker on its own. It only terminates a header the grammar
      built, and a body may carry it: ``fence()`` escapes ``<<`` inside a body and leaves
      ``>>>`` alone, so a body with ``>>>`` cannot close anything early. Rejecting it
      would delete JS ``x >>> 2``, C++ ``>>`` shifts and Markdown quotes —
      ``<<<END_UNTRUSTED_TOOL_OUTPUT>>>`` still needs ``<<<`` to be reassembled once the
      payload's own ``<<`` runs are broken;
    * two contiguous ``<`` build nothing either: C++ ``std::cout << x``, a bit shift
      ``x >> 2`` and a heredoc ``cat <<EOF`` are ordinary speech.
    """
    return text is not None and SERVICE_MARKER in text


def escape_fence_markers(text: str) -> str:
    """Break every ``<<`` run in ``text`` so no envelope token can be assembled.

    ``<<<`` becomes ``< < <`` — the convention the TextIngestor builder already used.
    Idempotent: the result contains no ``<<``, so a second pass is a no-op.
    """
    if "<<<" not in text and "<<" not in text:
        return text
    return _LT_RUN.sub(lambda match: " ".join(match.group(0)), text)


def break_envelope_tokens(text: str) -> str:
    """Break every ``<<<`` run, keeping ``<<`` intact (document-level guarantee).

    Same effect as :func:`escape_fence_markers` for the protocol, but narrower: a
    user-facing document may legitimately contain ``a << b`` or a heredoc, and rewriting
    two-character runs would edit text the user asked to see. Three contiguous ``<`` are
    what an opener needs, so breaking those is sufficient and lossless for everything else.
    """
    if "<<<" not in text:
        return text
    return _TOKEN_RUN.sub(lambda match: " ".join(match.group(0)), text)


def sanitize_user_text(text: str) -> str:
    """Prepare text a human typed for storage and prompts (input boundary).

    Three deterministic steps, in this order:

    1. map bracket look-alikes (U+FF1C and friends) to ASCII, so a typographic or
       fullwidth bracket cannot become an opener after some later normalisation;
    2. drop Unicode Default_Ignorable code points — an invisible character inside a
       token is a deliberate shatter, and it must not be persisted into history
       where it would reappear in every later prompt;
    3. break ``<<<`` runs — the only token that can open an envelope. That neutralises a
       hand-typed ``<<<HITL_CHOICE_RESUME …>>>`` resume and keeps ``HistorySanitationPolicy``
       from deleting the turn.

    Step 3 breaks three contiguous ``<``, not every ``<<``: ``std::cout << x``, a bit shift
    and a heredoc are the person's words, and the grammar cannot assemble an opener from
    two. Envelope *bodies* still escape every ``<<`` (:func:`escape_fence_markers`), because
    that text is not the user's own and fail-closed is free there.

    Deliberately **not** NFKC over the whole string: NFKC rewrites ``№42`` to
    ``No42``, splits ligatures and composes user words, i.e. it edits what the person
    said. The grammar is ASCII, so mapping the delimiters' look-alikes closes the
    same hole without touching the rest of the message.
    """
    if not text:
        return text
    return break_envelope_tokens(strip_default_ignorables(text.translate(_ANGLE_LOOKALIKES)))


def _sanitize_attr(spec: FenceSpec, value: str) -> str:
    cleaned = value.replace("\n", " ").replace("\r", " ").translate(_HEADER_BREAKERS)
    if spec.attr_style == "colon":
        # Free text (a filename): keep it readable, drop only what ends the header.
        return cleaned
    return "".join(char if char.isalnum() or char in _TOKEN_ATTR_SAFE else "_" for char in cleaned)


def _render_header(spec: FenceSpec, attrs: Mapping[str, str]) -> str:
    unknown = sorted(set(attrs) - set(spec.attrs))
    if unknown:
        msg = f"fence {spec.kind!r} has no attribute(s) {', '.join(unknown)}"
        raise ValueError(msg)
    missing = [name for name in spec.attrs if name not in attrs]
    if missing:
        msg = f"fence {spec.kind!r} requires attribute(s) {', '.join(missing)}"
        raise ValueError(msg)
    values = {name: _sanitize_attr(spec, attrs[name]) for name in spec.attrs}
    if spec.attr_style == "colon":
        suffix = "".join(values[name] for name in spec.attrs)
        return f"{spec.open_mark}{suffix}{spec.header_sep}"
    rendered = "".join(f" {name}={values[name]}" for name in spec.attrs)
    return f"{spec.open_mark}{rendered}{spec.header_sep}"


def fence(kind: FenceKind, body: str, /, **attrs: str) -> str:
    """Wrap ``body`` in the envelope of ``kind`` (body escaped, header validated).

    A payload that quotes this envelope's own close marker becomes the explicit
    ``[redacted-end-fence]`` placeholder; every other ``<<`` run is spaced out. Both
    forms are unparseable as a token, and the placeholder keeps the attempt visible
    to a human reading the trace.

    Raises:
        ValueError: unknown kind, missing/extra attribute, or a header-only kind.
    """
    spec = spec_for(kind)
    if spec.header_only:
        msg = f"fence {kind!r} carries no body; use fence_header()"
        raise ValueError(msg)
    header = _render_header(spec, attrs)
    close = close_marker(kind)
    safe_body = escape_fence_markers(body.replace(close, "[redacted-end-fence]"))
    return f"{header}\n{safe_body}\n{close}"


def fence_header(kind: FenceKind, /, **attrs: str) -> str:
    """Header-only envelope (``<<<HITL_CHOICE_RESUME …>>>``); never has a body."""
    spec = spec_for(kind)
    if not spec.header_only:
        msg = f"fence {kind!r} carries a body; use fence()"
        raise ValueError(msg)
    return _render_header(spec, attrs)


def _attr_pattern(spec: FenceSpec) -> str:
    if not spec.attrs:
        return ""
    if spec.attr_style == "colon":
        return "".join(rf"(?P<{name}>[^\n>]*)" for name in spec.attrs)
    return "".join(rf"\s+{name}=(?P<{name}>[^\s>]+)" for name in spec.attrs)


def block_pattern(kind: FenceKind, *, body_group: str | None = None) -> re.Pattern[str]:
    """Compiled pattern for one complete envelope, body between the newlines.

    ``body_group`` names the body group (``None`` leaves it unnamed), so a caller that
    needs the payload and one that only needs the span share the same grammar.
    """
    spec = spec_for(kind)
    if spec.header_only:
        msg = f"fence kind {kind!r} is header-only and has no block"
        raise ValueError(msg)
    body = f"(?P<{body_group}>.*?)" if body_group else ".*?"
    header = rf"{re.escape(spec.open_mark)}{_attr_pattern(spec)}{re.escape(spec.header_sep)}"
    return re.compile(rf"{header}\n{body}\n{re.escape(close_marker(kind))}", re.DOTALL)


def open_pattern(kind: FenceKind, *, header_group: str = "header") -> re.Pattern[str]:
    """Compiled pattern anchored at line start: the header line of one envelope."""
    spec = spec_for(kind)
    if spec.header_only:
        msg = f"fence kind {kind!r} is header-only; there is no body header"
        raise ValueError(msg)
    source = rf"^(?P<{header_group}>{re.escape(spec.open_mark)}{_attr_pattern(spec)}{re.escape(spec.header_sep)})\n"
    return re.compile(source, re.DOTALL)


@dataclass(frozen=True, slots=True)
class Fence:
    """One parsed envelope, addressed in the coordinates of the text it came from."""

    kind: FenceKind
    attrs: Mapping[str, str]
    body: str
    header: str
    start: int
    end: int

    def render(self) -> str:
        """The envelope exactly as it appears in the source text."""
        return self.header + "\n" + self.body + "\n" + close_marker(self.kind)


def iter_fences(text: str, *, kind: FenceKind | None = None) -> Iterator[Fence]:
    """Yield complete envelopes in text order (strict grammar: attributes required)."""
    if not text:
        return
    kinds: tuple[FenceKind, ...] = (kind,) if kind is not None else tuple(spec.kind for spec in _FENCE_SPECS)
    found: list[Fence] = []
    for current in kinds:
        spec = spec_for(current)
        if spec.header_only:
            continue
        for match in block_pattern(current).finditer(text):
            attrs = {name: match.group(name) or "" for name in spec.attrs}
            raw = match.group(0)
            header, body = raw.split("\n", 1)
            found.append(
                Fence(
                    kind=current,
                    attrs=attrs,
                    body=body[: body.rfind("\n")],
                    header=header,
                    start=match.start(),
                    end=match.end(),
                )
            )
    found.sort(key=lambda item: item.start)
    yield from found


def contains_fence(text: str | None, kind: FenceKind) -> bool:
    """True when ``text`` carries a complete envelope of ``kind``."""
    if not text:
        return False
    return header_prefix(kind) in text and close_marker(kind) in text


def count_fences(text: str, *, kind: FenceKind) -> int:
    """Number of complete envelopes of ``kind`` in ``text``."""
    return sum(1 for _ in iter_fences(text, kind=kind))


def strip_envelope(text: str, kind: FenceKind) -> str:
    """Drop envelope markers of ``kind`` and keep the inner bodies.

    Lenient on purpose: an unclosed marker stays verbatim. A user may quote a marker,
    and deleting that tail would delete their text. Only closed pairs are unwrapped.
    """
    if not text:
        return text
    open_mark = header_prefix(kind)
    close = close_marker(kind)
    pieces: list[str] = []
    cursor = 0
    while cursor < len(text):
        start = text.find(open_mark, cursor)
        if start < 0:
            pieces.append(text[cursor:])
            break
        header_end = text.find(">>>", start + len(open_mark))
        if header_end < 0:
            pieces.append(text[cursor:])
            break
        body_start = header_end + 3
        close_at = text.find(close, body_start)
        if close_at < 0:
            pieces.append(text[cursor:])
            break
        pieces.append(text[cursor:start])
        pieces.append(text[body_start:close_at])
        cursor = close_at + len(close)
    return "".join(pieces)


def strip_all_envelopes(text: str) -> str:
    """Remove every machine envelope from text meant for a human (ADR 0025 / S2).

    Unlike :func:`strip_envelope`, which serves prompt paths and hunts for a ``>>>``
    header terminator, this walks the registry: a complete body envelope of any kind
    is replaced by its body, and a header-only envelope is deleted with its line.
    The grammar comes from ``block_pattern``, so the header-only kinds (whose header
    ends with a newline, not ``>>>``) are unwrapped too.

    Nested envelopes are handled by registry order: ``tool_output`` is unwrapped
    before the ``attachment`` notice that lives inside it.
    """
    if not text:
        return text
    out = text
    for spec in _FENCE_SPECS:
        if spec.header_only:
            out = _HEADER_ONLY_LINE[spec.kind].sub("", out)
            continue
        out = block_pattern(spec.kind, body_group="body").sub(_keep_body_group, out)
    return out


def _keep_body_group(match: re.Match[str]) -> str:
    """Replacement for :func:`strip_all_envelopes`: the payload, not the envelope."""
    return match.group("body")


def machine_envelope_pattern() -> re.Pattern[str]:
    """Case-insensitive union of machine envelopes, as they appear mid-text.

    Protocol markers are Latin-heavy plumbing, not prose: a reply-locale detector that
    reads them counts ``<<"HITL_CHOICE_RESUME`` as English words. The union is built
    from this module's grammar so a new fence kind cannot leave a detector behind.
    """
    resume = rf"{re.escape(header_prefix('hitl_resume'))}[^>]*>>>"
    label = rf"{re.escape(header_prefix('hitl_label'))}[\s\S]*?{re.escape(close_marker('hitl_label'))}"
    tool = rf"{re.escape(header_prefix('tool_output'))}[^>]*>>>[\s\S]*?{re.escape(close_marker('tool_output'))}"
    return re.compile(rf"{resume}|{label}|{tool}", re.IGNORECASE)


def normalise_unicode(text: str) -> str:
    """NFKC view used for *comparison* only (never for stored text).

    Exposed so a caller that needs to reason about a payload's canonical form does not
    pick its own normalisation. ``sanitize_user_text`` does not use it: rewriting
    ``№42`` into ``No42`` would edit what the person actually wrote.
    """
    return unicodedata.normalize("NFKC", text)


__all__ = [
    "FENCE_SPECS",
    "SERVICE_MARKER",
    "Fence",
    "FenceKind",
    "FenceSpec",
    "block_pattern",
    "break_envelope_tokens",
    "close_marker",
    "contains_envelope_marker",
    "contains_fence",
    "count_fences",
    "escape_fence_markers",
    "fence",
    "fence_header",
    "header_prefix",
    "iter_fences",
    "machine_envelope_pattern",
    "normalise_unicode",
    "open_pattern",
    "sanitize_user_text",
    "spec_for",
    "strip_all_envelopes",
    "strip_envelope",
]
