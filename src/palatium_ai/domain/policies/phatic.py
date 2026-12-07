# src/palatium_ai/domain/policies/phatic.py

"""Has this thread already been greeted? A state question, not a wording one.

The social row renders a greeting template (I20: a greeting has no source material, so no
model composes it). The defect was that the template ignored the thread: the second social
turn of a conversation opened with «Здравствуйте!» again, and «мы уже здоровались» was
answered with a greeting, i.e. the assistant contradicted the user and itself.

Four deterministic signals, all from state the turn already holds:

* the thread's previous assistant answers start with the shipped greeting
  (``domain/policies/copy_template.py`` compares against our own copy, not user phrases);
* the user says the greeting already happened («мы уже здоровались») — a bounded lexicon, the
  same accepted pattern as the profile-capture predicate. It is a *state claim about the
  conversation*, not an intent classifier: it can only suppress a greeting, never author one;
* the user merely restates the verified name we already hold («гена» after «Тебя зовут Гена.»)
  — a reply to the previous turn, not an arrival. A greeting is licensed by the thread's
  opening or by the user's own greeting, never by every phatic utterance;
* the user restates an **inferred** name — the same reply, but the trust axis forbids asserting
  it, so the answer is the shipped confirmation question (ADR 0008).

The answer to none of them is a new opening: «already greeted» and «already claimed» are
answered with the shipped phatic continuation line — a line, not a capability dump
by the composed writer with ``phatic_opening`` in context (ADR 0020); a restated
**verified** name is acknowledged by the identity renderer, and a restated **inferred**
name is confirmation-asked with the shipped slot question (ADR 0008). Social
continuation lines are no longer product voice (alive 2026-12-01).
"""

from __future__ import annotations

import re

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

from palatium_ai.domain.policies.copy_template import matches_any_template

#: Why a social turn does (or does not) open with the greeting template. One closed set,
#: because the renderer and the tests must agree on *why* a card replaced a greeting.
OPENING: Final = "opening"
#: The closed set for the per-turn thread fact the writer receives. It is *state*, not
#: wording: a greeting is licensed only by ``opening`` (no assistant answer yet), so a
#: second social turn continues the conversation instead of opening it again.
PhaticOpeningKind = Literal["opening", "prior"]
PRIOR_GREETING: Final = "prior_greeting"
CLAIMED_PRIOR_GREETING: Final = "claimed_prior_greeting"
#: The user restated a **verified** name we hold: acknowledge it, do not greet again.
REPEATS_KNOWN_NAME: Final = "repeats_known_name"
#: The same restatement against an **inferred** name: ask to confirm, never assert (ADR 0008).
REPEATS_UNCONFIRMED_NAME: Final = "repeats_unconfirmed_name"

#: Edge punctuation that does not change what the user said (the reply is compared, not
#: rewritten): «гена!» and «« Гена »» restate the same name. ``?`` is deliberately absent:
#: «гена?» is a question, not a restatement, and must stay a real turn.
_EDGE_PUNCTUATION = " \t\r\n«»\"'`„“”;:,.!"

#: Explicit claims that this conversation is past its opening. Narrow on purpose: «здравствуй»
#: in a fresh thread is a greeting, not a claim about the past.
_PRIOR_GREETING_CLAIMS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:мы|я)\s+(?:уже\s+)?(?:здоровал(?:ся|ись)|здороваемся|приветствовал(?:и)?)\b", re.IGNORECASE),
    re.compile(r"\bуже\s+(?:здоровал(?:ся|ись)|здороваемся|поздоровал(?:ся|ись))\b", re.IGNORECASE),
    re.compile(r"\b(?:we|i)\s+(?:already\s+)?(?:said\s+(?:hi|hello)|greeted)\b", re.IGNORECASE),
    re.compile(r"\balready\s+(?:said\s+(?:hi|hello)|greeted)\b", re.IGNORECASE),
)


def claims_prior_greeting(user_text: str) -> bool:
    """True when the user states that the greeting already happened in this thread."""
    text = (user_text or "").strip()
    if not text:
        return False
    return any(pattern.search(text) for pattern in _PRIOR_GREETING_CLAIMS)


def has_prior_greeting(prior_assistant_texts: Sequence[str], *, templates: Sequence[str]) -> bool:
    """True when an earlier answer of this thread opens with one of the greeting templates."""
    return any(matches_any_template(text, tuple(templates)) for text in prior_assistant_texts if text)


def restates_name(user_text: str, name: str | None) -> bool:
    """Is this utterance a bare restatement of ``name`` — no question, no sentence?

    Structural, not semantic: edge punctuation, case and layout are not meaning (««Гена!»» =
    «гена»), while ``?`` is («гена?» asks about the name and must stay a real turn). A value
    we cannot compare exactly is never a restatement, so nothing here can guess a name.
    """
    normalized = " ".join((name or "").split()).casefold()
    if not normalized:
        return False
    raw = (user_text or "").strip()
    if "?" in raw:
        return False
    reply = " ".join(raw.strip(_EDGE_PUNCTUATION).split()).casefold()
    return bool(reply) and reply == normalized


@dataclass(frozen=True, slots=True)
class PhaticOpening:
    """One decision: does this social turn open with the greeting, and why not."""

    greet: bool
    reason: str


def decide_greeting(
    *,
    user_text: str,
    prior_assistant_texts: Sequence[str],
    verified_name: str | None = None,
    unconfirmed_name: str | None = None,
    templates: Sequence[str] = (),
    phatic_opening: PhaticOpeningKind | None = None,
) -> PhaticOpening:
    """The single owner of "may this turn greet?" — state signals first, wording never.

    Why state and not wording: the assistant greeted «Здравствуйте, гена!» on a turn whose only
    content was the name it had just confirmed. A greeting is licensed by the thread's opening
    (or by the user's own greeting), never by *any* phatic utterance — a bare echo of a stored
    fact advances nothing and reads as if the assistant forgot the turn.

    A restatement is answered by what the assistant *knows*, which is why the trust of the held
    name is part of the decision: a verified name is acknowledged, an inferred one is only
    asked about (ADR 0008) — and that question is the shipped confirmation wording, so the
    answer can be captured by ``SlotAnswerPolicy`` and becomes a verified fact.

    ``phatic_opening`` is the turn's own thread fact (``opening``/``prior``). It is primary
    because it is state: an assistant answer composed by the model («Привет! Я на связи.»)
    opens the thread exactly as much as the shipped template, and the wording check below
    cannot see it. The template comparison stays as the fallback for callers that build the
    decision from the window alone (tests, replay), so the old signal is never lost.
    """
    if claims_prior_greeting(user_text):
        return PhaticOpening(greet=False, reason=CLAIMED_PRIOR_GREETING)
    has_answer = any(text.strip() for text in prior_assistant_texts if text)
    if not has_answer and phatic_opening != "prior":
        # Nothing has been answered yet: «гена» as the first line is an introduction.
        return PhaticOpening(greet=True, reason=OPENING)
    if restates_name(user_text, verified_name):
        return PhaticOpening(greet=False, reason=REPEATS_KNOWN_NAME)
    if restates_name(user_text, unconfirmed_name):
        return PhaticOpening(greet=False, reason=REPEATS_UNCONFIRMED_NAME)
    if phatic_opening == "prior":
        # The thread is open by state, whatever the previous answer happened to say.
        return PhaticOpening(greet=False, reason=PRIOR_GREETING)
    if has_prior_greeting(prior_assistant_texts, templates=templates):
        return PhaticOpening(greet=False, reason=PRIOR_GREETING)
    return PhaticOpening(greet=True, reason=OPENING)


__all__ = [
    "CLAIMED_PRIOR_GREETING",
    "OPENING",
    "PRIOR_GREETING",
    "REPEATS_KNOWN_NAME",
    "REPEATS_UNCONFIRMED_NAME",
    "PhaticOpening",
    "PhaticOpeningKind",
    "claims_prior_greeting",
    "decide_greeting",
    "has_prior_greeting",
    "restates_name",
]
