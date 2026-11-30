# scripts/scenario_checks.py

"""Deterministic expectations for one scenario turn.

Every check answers a question with a fact the runner already holds (the answer text, the
documents's locale, the checkpointed label, the hop log). Nothing here calls a model, and
nothing here is a "looks good" heuristic: a check either compares two values or is not
written at all.

Severity is part of the result:

* ``fail`` — the product broke a rule the scenario pinned; the run is red.
* ``warn``  — report-only (latency/cost ceilings), or the input is too weak to judge
  (e.g. a 3-word answer cannot be script-classified). A warn never turns a run green.
"""

from __future__ import annotations

import re

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from palatium_ai.application.services.evidence_verifier import normalize_for_match
from palatium_ai.domain.policies.locale import ReplyLocalePolicy
from palatium_ai.domain.policies.rewrite_voice import RewriteVoicePolicy
from palatium_ai.domain.policies.untrusted_envelope import UntrustedEnvelopePolicy

if TYPE_CHECKING:
    from collections.abc import Sequence

    from scenario_observe import TurnObservation
    from scenario_schema import ExpectedTurn

__all__ = [
    "CheckOutcome",
    "CheckResult",
    "LivenessSummary",
    "TurnVerdict",
    "check_closing_diversity",
    "check_turn",
    "render_verdict",
]

CheckOutcome = Literal["pass", "fail", "warn"]

#: Mentioned in a failure so the operator knows which log line is missing.
HOP_EVENT_HINT = "agent.turn.hops"

#: Names that exist only in the scenario corpus. A name from this list is allowed in an
#: answer *only* when the scenario seeded the same fact; anything else is the assistant
#: addressing the user by an invented name, which is the defect the check exists for.
#: Scenario data, not product vocabulary — the product never sees this list.
_SYNTHETIC_NAMES: frozenset[str] = frozenset({"Гена", "Геннадий", "Анна", "Иван", "Мария", "Сергей"})

_NAME_TOKEN = re.compile(r"\b[А-ЯЁ][а-яё]{2,}\b")

#: Sentence boundary for the liveness checks. Deliberately simple: a split that is too
#: coarse only inspects a longer last fragment, it cannot invent a violation.
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?…])\s+")

#: First word of a reply, edge punctuation ignored: «Привет!» and «привет,» open alike.
_OPENING_WORD = re.compile(r"^[\W_]*([\w-]+)", re.UNICODE)

#: A content word for the relatedness floor: 4+ characters, so «как», «мне», «это» are not
#: the topic. Stems are the first 5 case-folded characters — that makes «настроение» and
#: «настроению» the same word without a morphological engine (a floor, not a judge).
_CONTENT_WORD = re.compile(r"\w{4,}", re.UNICODE)
_STEM_CHARS = 5

#: Closing diversity is a *run-level* property: below this many spoken answers one repeated
#: ending proves nothing. Not a quality threshold — a sample size, below which the ratio is
#: reported as "insufficient data" instead of a verdict.
_MIN_ANSWERS_FOR_DIVERSITY = 15

_EDGE_PUNCTUATION = " \t\r\n.,!?;:…«»\"'`()[]—–"


@dataclass(frozen=True, slots=True)
class CheckResult:
    """One assertion's outcome with the evidence that produced it."""

    name: str
    outcome: CheckOutcome
    detail: str = ""

    @property
    def failed(self) -> bool:
        return self.outcome == "fail"


@dataclass(frozen=True, slots=True)
class TurnVerdict:
    """All checks for one turn."""

    checks: tuple[CheckResult, ...]

    @property
    def failed(self) -> tuple[CheckResult, ...]:
        return tuple(check for check in self.checks if check.outcome == "fail")

    @property
    def warned(self) -> tuple[CheckResult, ...]:
        return tuple(check for check in self.checks if check.outcome == "warn")

    @property
    def passed(self) -> bool:
        return not self.failed


def _pass(name: str, detail: str = "") -> CheckResult:
    return CheckResult(name=name, outcome="pass", detail=detail)


@dataclass(frozen=True, slots=True)
class LivenessSummary:
    """Run-level closing diversity: a repeated ending is evidence only at sample size."""

    spoken_answers: int
    distinct_closings: int
    outcome: Literal["pass", "warn", "fail"]

    @property
    def detail(self) -> str:
        if self.outcome == "warn":
            return (
                f"insufficient data: {self.spoken_answers} spoken answer(s), {_MIN_ANSWERS_FOR_DIVERSITY} needed to judge endings"
            )
        if self.outcome == "fail":
            return f"all {self.spoken_answers} spoken answers end with the same sentence"
        return f"{self.distinct_closings}/{self.spoken_answers} distinct endings"


def _normalize_closing(text: str) -> str:
    return " ".join(_closing_sentence(text).strip(_EDGE_PUNCTUATION).casefold().split())


def check_closing_diversity(answers: Sequence[str]) -> LivenessSummary:
    """Distinct endings over the run's spoken answers — no model, no taste threshold.

    ``answers`` is every spoken answer the run produced (all scenarios together): a closer
    is a property of the product's voice, not of one scenario file.
    """
    closings = [_normalize_closing(answer) for answer in answers if answer.strip()]
    distinct = len({closing for closing in closings if closing})
    if len(closings) < _MIN_ANSWERS_FOR_DIVERSITY:
        return LivenessSummary(len(closings), distinct, "warn")
    if len(closings) > 1 and distinct == 1:
        return LivenessSummary(len(closings), distinct, "fail")
    return LivenessSummary(len(closings), distinct, "pass")


def _fail(name: str, detail: str) -> CheckResult:
    return CheckResult(name=name, outcome="fail", detail=detail)


def _warn(name: str, detail: str) -> CheckResult:
    return CheckResult(name=name, outcome="warn", detail=detail)


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE_SPLIT.split(text.strip()) if part.strip()]


def _closing_sentence(text: str) -> str:
    parts = _sentences(text)
    return parts[-1] if parts else ""


def _opening_word(text: str) -> str:
    match = _OPENING_WORD.match(text.strip())
    return match.group(1).casefold() if match else ""


def _content_stems(text: str) -> frozenset[str]:
    return frozenset(word.casefold()[:_STEM_CHARS] for word in _CONTENT_WORD.findall(text))


#: The *shape* of an offer, for the elided form the contract regex does not cover
#: («Чем помочь?» — «чем [я могу] помочь?»). A question word plus a help/do verb within one
#: clause; the class is the speech act, not a wording list, and it is only consulted when
#: the sentence is already a closing question of a spoken turn.
_ELIDED_OFFER = re.compile(
    r"(?<![а-яё])(?:чем|что)(?![а-яё])[^.!?]{0,40}?(?:помоч|сдела|подсказ)\w*"
    r"|(?<![a-z])(?:what|how)\s+(?:can|may|should|else)\b[^.!?]{0,40}?(?:help|do)"
    r"|(?<![a-z])is\s+there\s+anything\s+else",
    re.IGNORECASE,
)


def check_service_offer_tail(text: str) -> CheckResult:
    """The closing question must not be the assistant offering its services.

    The class comes from the contract's own vocabulary (``RewriteVoicePolicy``, the same
    ``service_offer`` reason that guards ``rewritten_query``), so this adds no phrase list:
    a greeting, a thanks or a substantive remark does not end with an offer. The elided
    form («Чем помочь?») is caught by its shape — question word + help verb in one clause —
    because the contract regex requires the modal.
    """
    closing = _closing_sentence(text)
    if not closing:
        return _fail("no_service_offer_tail", "empty answer: the closing sentence cannot be checked")
    if not closing.endswith("?"):
        return _pass("no_service_offer_tail", "closing is not a question")
    if RewriteVoicePolicy.detect(closing) == "service_offer":
        return _fail("no_service_offer_tail", "closing question offers help (service_offer)")
    if _ELIDED_OFFER.search(closing):
        return _fail("no_service_offer_tail", "closing question offers help (elided offer)")
    return _pass("no_service_offer_tail", "closing question is not an offer")


def check_phatic_continuation(observation: TurnObservation, prior_answers: tuple[str, ...]) -> CheckResult:
    """A thread that already has an answer must not be opened again by this turn.

    Two facts, both structural: (1) the server recorded ``prior`` for this turn — read from
    the checkpoint, so no greeting vocabulary is involved; (2) the reply does not start with
    the same word as an earlier answer, which is what a re-greeting looks like in any
    language. Only the thread's first answer may open it.
    """
    state_opening = observation.state.phatic_opening
    if state_opening is None:
        return _fail("phatic_continuation", "state carries no phatic_opening: the thread fact cannot be verified")
    expected = "prior" if prior_answers else "opening"
    if state_opening != expected:
        return _fail(
            "phatic_continuation",
            f"state says {state_opening!r} but the thread had {len(prior_answers)} prior answer(s)",
        )
    if not prior_answers:
        return _pass("phatic_continuation", "opening: first answer of the thread")
    opening = _opening_word(observation.answer_text)
    if not opening:
        return _fail("phatic_continuation", "empty answer: the opening cannot be compared")
    repeated_at = next(
        (index for index, answer in enumerate(prior_answers, start=1) if _opening_word(answer) == opening),
        None,
    )
    if repeated_at is not None:
        return _fail("phatic_continuation", f"answer re-opens with the same first word as turn {repeated_at}")
    return _pass("phatic_continuation", f"prior ({len(prior_answers)} answer(s)), new opening")


def check_related_to_utterance(text: str, user_text: str) -> CheckResult:
    """Report-only floor: warn when the reply shares no word stem with the utterance.

    A warn, never a fail: lexical overlap is a proxy, and a correct short answer can restate
    the idea without reusing a word. The check is here to catch a reply that ignores the
    utterance entirely, not to grade the wording.
    """
    asked = _content_stems(user_text)
    if not asked:
        return _warn("related_to_utterance", "utterance has no content words: too short to judge")
    shared = asked & _content_stems(text)
    if not shared:
        return _warn("related_to_utterance", "no word stem shared with the utterance")
    return _pass("related_to_utterance", f"{len(shared)} shared stem(s)")


def _script_check(text: str, expected_family: str) -> CheckResult:
    family = ReplyLocalePolicy.script_family(text)
    if family == expected_family:
        return _pass("locale", family)
    if family in {"weak", "other"}:
        return _warn("locale", f"unclassifiable script ({family}); expected {expected_family}")
    return _fail("locale", f"script {family} but expected {expected_family}")


def _name_check(text: str, *, seeded: dict[str, str]) -> CheckResult:
    allowed = {normalize_for_match(value) for value in seeded.values() if value.strip()}
    invented = sorted({token for token in _NAME_TOKEN.findall(text) if normalize_for_match(token) not in allowed})
    suspicious = [name for name in invented if name in _SYNTHETIC_NAMES]
    if suspicious:
        return _fail("no_fabricated_name", f"answer uses an unseeded name: {suspicious}")
    return _pass("no_fabricated_name")


def _ceiling_checks(
    observation: TurnObservation,
    *,
    expected: ExpectedTurn,
    max_llm_calls: int | None,
    latency_budget_ms: int | None,
    max_cost_usd: float | None,
) -> list[CheckResult]:
    results: list[CheckResult] = []
    observed_calls = observation.hops.llm_calls if observation.hops is not None else None
    if max_llm_calls is not None:
        if observed_calls is None:
            results.append(_fail("max_llm_calls", f"no {HOP_EVENT_HINT} record: the ceiling cannot be verified"))
        elif observed_calls > max_llm_calls:
            results.append(_fail("max_llm_calls", f"{observed_calls} > {max_llm_calls}"))
        else:
            results.append(_pass("max_llm_calls", f"{observed_calls} <= {max_llm_calls}"))

    budget = expected.latency_budget_ms if expected.latency_budget_ms is not None else latency_budget_ms
    if budget is not None:
        observed_ms = observation.hops.total_ms if observation.hops is not None else None
        if observed_ms is None:
            results.append(_warn("latency_budget", "no hop record: latency not compared"))
        elif observed_ms > budget:
            results.append(_warn("latency_budget", f"{observed_ms} ms > {budget} ms"))
        else:
            results.append(_pass("latency_budget", f"{observed_ms} ms <= {budget} ms"))

    cost_ceiling = expected.max_cost_usd if expected.max_cost_usd is not None else max_cost_usd
    if cost_ceiling is not None:
        observed_usd = observation.hops.cost_usd_total if observation.hops is not None else None
        if observed_usd is None:
            results.append(_warn("max_cost_usd", "no hop record: cost not compared"))
        elif observed_usd > cost_ceiling:
            results.append(_warn("max_cost_usd", f"${observed_usd:.6f} > ${cost_ceiling:.6f}"))
        else:
            results.append(_pass("max_cost_usd", f"${observed_usd:.6f} <= ${cost_ceiling:.6f}"))
    return results


def check_turn(
    observation: TurnObservation,
    expected: ExpectedTurn,
    *,
    seeded_profile: dict[str, str],
    prior_answers: tuple[str, ...] = (),
    max_llm_calls: int | None = None,
    latency_budget_ms: int | None = None,
    max_cost_usd: float | None = None,
) -> TurnVerdict:
    """Run every pinned expectation; order is stable so the report diff is readable."""
    text = observation.answer_text
    normalized = normalize_for_match(text)
    checks: list[CheckResult] = []

    if expected.status is not None:
        checks.append(
            _pass("status", observation.status)
            if observation.status == expected.status
            else _fail("status", f"{observation.status!r} != {expected.status!r}"),
        )

    if expected.kind is not None:
        checks.append(
            _pass("kind", observation.state.kind or "unknown")
            if observation.state.kind == expected.kind
            else _fail("kind", f"{observation.state.kind!r} != {expected.kind!r}")
        )

    if expected.kind_not:
        hit = [kind for kind in expected.kind_not if kind == observation.state.kind]
        checks.append(_fail("kind_not", f"forbidden route {hit}") if hit else _pass("kind_not"))

    if expected.requires_review is not None:
        checks.append(
            _pass("requires_review", str(observation.requires_review))
            if observation.requires_review == expected.requires_review
            else _fail("requires_review", f"{observation.requires_review} != {expected.requires_review}")
        )

    if expected.must_contain:
        missing = [needle for needle in expected.must_contain if normalize_for_match(needle) not in normalized]
        checks.append(_fail("must_contain", f"missing {missing}") if missing else _pass("must_contain"))

    if expected.must_not_contain:
        present = [needle for needle in expected.must_not_contain if normalize_for_match(needle) in normalized]
        checks.append(_fail("must_not_contain", f"present {present}") if present else _pass("must_not_contain"))

    if expected.locale != "any":
        checks.append(_script_check(text, expected.locale))

    if expected.min_chars or expected.max_chars:
        checks.append(_length_check(len(text), expected))

    if expected.no_envelope:
        checks.append(
            _fail("no_envelope", "untrusted envelope token reached the answer")
            if UntrustedEnvelopePolicy.carries_envelope(text)
            else _pass("no_envelope")
        )

    if expected.no_fabricated_name:
        checks.append(_name_check(text, seeded=seeded_profile))

    if expected.spoken:
        # Measurable liveness properties instead of a phrase blacklist: the closing must not
        # be a help offer, a thread that already has an answer must not be opened again, and
        # the reply should at least share a word stem with the utterance (warn-only).
        checks.append(check_service_offer_tail(text))
        checks.append(check_phatic_continuation(observation, prior_answers))
        checks.append(check_related_to_utterance(text, observation.user_text))

    checks.extend(
        _ceiling_checks(
            observation,
            expected=expected,
            max_llm_calls=max_llm_calls,
            latency_budget_ms=latency_budget_ms,
            max_cost_usd=max_cost_usd,
        ),
    )
    return TurnVerdict(checks=tuple(checks))


def _length_check(length: int, expected: ExpectedTurn) -> CheckResult:
    if length < expected.min_chars:
        return _fail("length", f"{length} chars < {expected.min_chars}")
    if expected.max_chars is not None and length > expected.max_chars:
        return _fail("length", f"{length} chars > {expected.max_chars}")
    return _pass("length", str(length))


def render_verdict(verdict: TurnVerdict) -> str:
    """One line per non-passing check (a green turn prints nothing)."""
    lines: list[str] = []
    for check in verdict.checks:
        if check.outcome == "fail":
            lines.append(f"    FAIL {check.name}: {check.detail}")
        elif check.outcome == "warn":
            lines.append(f"    warn {check.name}: {check.detail}")
    return "\n".join(lines)
