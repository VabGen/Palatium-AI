# src/palatium_ai/domain/policies/untrusted_envelope.py

"""What a deterministic emitter may show a human when the source carries a fence (ADR 0025).

The Formatter has paths that turn already-written text into a ``ContentDocument``
without a model: the emergency fallback after an LLM failure, the GFM render of a
worker-owned draft, and the fast-path passthrough. Their input is
``worker_summary`` / ``final_text`` — text a worker produced, which may legitimately
be (or contain) an untrusted tool envelope, because the worker was the one reading
the tool. Painting that source as-is would print ``<<<UNTRUSTED_TOOL_OUTPUT …>>>``
as the answer: the user sees the protocol, and the client renders a body that was
supposed to stay data.

The rule is one line: **a deterministic emitter never paints an envelope token**.

Detection is deliberately **loose** (``<<<`` anywhere), while removal is **grammar
based**. The asymmetry is the same one ``contains_untrusted_tool_output`` already
uses: a payload can carry a one-line or unclosed marker pair that no strict parser
accepts, and a gate that says "not an envelope" for it would paint the opener. So:

* ``carries_envelope`` — any ``<<<`` at all; the caller must prefer the LLM path
  (which treats the envelope as data by contract) instead of blockifying it.
* ``unwrap`` — with no LLM left, drop every *complete* envelope and keep the payload;
  a remaining token run is broken so nothing parses as protocol, while ``<<`` in the
  payload (``a << b``, a heredoc) is left alone. Empty result means there is nothing
  a human may see, and the caller must fail honestly rather than invent an answer.
"""

from __future__ import annotations

from palatium_ai.core.prompting.fences import (
    SERVICE_MARKER,
    break_envelope_tokens,
    escape_fence_markers,
    strip_all_envelopes,
)


class UntrustedEnvelopePolicy:
    """Pure decision + transform for untrusted envelopes on deterministic emit paths."""

    @staticmethod
    def carries_envelope(text: str | None) -> bool:
        """True when ``text`` carries any envelope token, complete or not (fail-closed)."""
        if not text:
            return False
        return SERVICE_MARKER in text

    @staticmethod
    def unwrap(text: str | None) -> str:
        """Drop complete envelopes, keep the payload, break leftover tokens, trim."""
        if not text:
            return ""
        return break_envelope_tokens(strip_all_envelopes(text)).strip()

    @staticmethod
    def preview(text: str | None, *, max_chars: int) -> str:
        """Transient chat preview: unwrap, then break every ``<<`` run.

        The preview is painted before the real answer and is not a document: it must be
        unable to display an opener at all, so an unclosed marker typed by a worker reads
        as text, not as the start of an envelope. Stricter than ``unwrap`` because nothing
        here is a verbatim extract the user asked to see character for character.
        """
        if not text:
            return ""
        return escape_fence_markers(strip_all_envelopes(text)).strip()[:max_chars]


__all__ = ["UntrustedEnvelopePolicy"]
