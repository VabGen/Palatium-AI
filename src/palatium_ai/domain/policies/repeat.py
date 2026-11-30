# src/palatium_ai/domain/policies/repeat.py

"""Fingerprint of a finished answer and the repeat fuse that reads it.

Two jobs, one measurement:

* **answer_hash** — the ``answer.writer`` line must be able to say *which* answer this was
  without putting user text into logs (I4/020 whitelist). A short digest over the normalized
  text is enough to join two identical answers and to count a series.
* **repeat fuse** — an answer already given to the *same ask in this thread* is a defect: the
  deterministic paths are stateless, so a turn that failed to advance re-renders the same
  sentence forever. Once the fuse has admitted the failure, the admission must **hold**: the
  next repeat compares against the whole window, not against the admission line itself, so a
  turn cannot oscillate «card → admission → card» (owner S2).

Why the pair, not the neighbour: comparing only adjacent answers made the fuse forget its own
verdict one turn later — the admission is a different text, so the following card looked new.
Counting *occurrences of (ask, answer) in the window* keeps the admission sticky without a new
turn flag: an answer that advances the tread is a different text (or answers a different ask),
so it naturally leaves the blocked set.

Normalization is whitespace + case only. It is deliberately *not* semantic: two answers that
differ in wording are not a repeat, and calling them one would hide a real change.
"""

from __future__ import annotations

import hashlib

from collections.abc import Sequence
from dataclasses import dataclass

#: Digest length. 16 hex chars = 64 bits: collision-free for a thread, short enough to read.
_HASH_CHARS = 16

#: One prior reply: the ask that produced it and the answer text.
AnswerPair = tuple[str, str]


def normalize_answer(text: str) -> str:
    """Whitespace and case are not meaning: reflow must not hide a repeated answer."""
    return " ".join((text or "").split()).casefold()


def answer_hash(text: str) -> str:
    """Stable short digest of the normalized answer (log-safe: carries no user content)."""
    return hashlib.sha256(normalize_answer(text).encode("utf-8")).hexdigest()[:_HASH_CHARS]


@dataclass(frozen=True, slots=True)
class AnswerFingerprint:
    """What the log needs to know about one answer, measured once."""

    answer_hash: str
    chars: int
    #: 1 = the previous answer differs; 2+ = the answer has been rendered verbatim before.
    identical_streak: int
    #: True when the current ask repeats the ask that produced the previous answer.
    same_input: bool
    #: How many prior replies in the window already closed *this exact ask* with *this exact
    #: answer*. ``> 0`` is the fuse's verdict; unlike ``identical_streak`` it survives an
    #: admission inserted between two repeats (S2), so it is the number that says "stuck".
    same_ask_repeats: int

    @property
    def repeated(self) -> bool:
        return self.same_ask_repeats > 0

    def as_log_fields(self) -> dict[str, object]:
        """Fields of the ``answer.writer`` line — names are stable for dashboards."""
        return {
            "answer_hash": self.answer_hash,
            "answer_chars": self.chars,
            "identical_streak": self.identical_streak,
            "same_input": self.same_input,
            "same_ask_repeats": self.same_ask_repeats,
        }


def fingerprint_answer(
    *,
    text: str,
    prior_turns: Sequence[AnswerPair] = (),
    current_user_text: str = "",
) -> AnswerFingerprint:
    """Measure one answer against the (ask, answer) pairs already in the thread."""
    normalized = normalize_answer(text)
    streak = 1
    for _ask, prior in reversed(tuple(prior_turns)):
        if normalize_answer(prior) != normalized:
            break
        streak += 1
    ask = normalize_answer(current_user_text)
    same_ask_repeats = sum(
        1
        for prior_ask, prior_answer in prior_turns
        if normalize_answer(prior_answer) == normalized and normalize_answer(prior_ask) == ask
    )
    previous_ask = normalize_answer(prior_turns[-1][0]) if prior_turns else ""
    same_input = bool(previous_ask) and bool(ask) and previous_ask == ask
    return AnswerFingerprint(
        answer_hash=answer_hash(text),
        chars=len((text or "").strip()),
        identical_streak=streak,
        same_input=same_input,
        same_ask_repeats=same_ask_repeats,
    )


@dataclass(frozen=True, slots=True)
class RepeatVerdict:
    """Outcome of the fuse: may this answer leave as-is?"""

    blocked: bool
    reason: str
    fingerprint: AnswerFingerprint


class RepeatGuard:
    """Pure decision: is this answer a repeat that must be replaced by an admission?"""

    @classmethod
    def evaluate(
        cls,
        *,
        answer_text: str,
        user_text: str,
        prior_turns: Sequence[AnswerPair] = (),
        idempotent_state_answer: bool = False,
        composed_answer: bool = False,
    ) -> RepeatVerdict:
        """``idempotent_state_answer``: the answer reads stored state or our shipped copy.

        The fuse exists to report a fault the assistant caused (a card re-rendered, a model
        rewording the same paragraph). A row that reads a stored fact or renders our own
        template has no such fault: the user asked the same thing twice and the answer is
        still the same fact or the same greeting. Replacing it with «это сбой с моей стороны»
        would be a false admission about our own behaviour, so the verdict is
        ``idempotent_state_answer`` and the truthful answer leaves unchanged. The measurement
        stays: ``same_ask_repeats`` still counts, so dashboards see the repeat.

        ``composed_answer``: the text was authored for this dialog (a worker draft or the
        composed writer), not re-rendered by a stateless path. A verbatim repeat is then
        the author's answer to the same ask, and the answer is already on screen: replacing
        it with the admission is a post-stream swap of a real answer (live 2026-11-25). The
        fuse still replaces the class it was built for — cards, shipped copy and other
        stateless renders — where a repeat really means the turn failed to advance.
        """
        fingerprint = fingerprint_answer(
            text=answer_text,
            prior_turns=prior_turns,
            current_user_text=user_text,
        )
        if fingerprint.repeated and idempotent_state_answer:
            return RepeatVerdict(blocked=False, reason="idempotent_state_answer", fingerprint=fingerprint)
        if fingerprint.repeated and composed_answer:
            return RepeatVerdict(blocked=False, reason="composed_answer", fingerprint=fingerprint)
        if fingerprint.repeated:
            # The pair already happened in this window: this turn is not advancing, whatever
            # the previous line was (an answer, an admission, or an older repeat).
            return RepeatVerdict(blocked=True, reason="identical_answer_same_ask", fingerprint=fingerprint)
        if fingerprint.identical_streak > 1 and not fingerprint.same_input:
            # The same fact answers two different questions: not a loop, just a fact.
            return RepeatVerdict(blocked=False, reason="different_ask", fingerprint=fingerprint)
        return RepeatVerdict(blocked=False, reason="first_answer", fingerprint=fingerprint)


__all__ = [
    "AnswerFingerprint",
    "AnswerPair",
    "RepeatGuard",
    "RepeatVerdict",
    "answer_hash",
    "fingerprint_answer",
    "normalize_answer",
]
