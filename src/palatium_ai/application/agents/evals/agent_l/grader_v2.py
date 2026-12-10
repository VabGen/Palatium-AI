"""Prepared — NOT applied — v2 grader for the L / L-test2 acceptance sets.

Why a v2 exists
---------------
The frozen v1 check ``no_empty_claim`` decides "the answer claims there is no data"
by matching a fixed phrase list (``_EMPTY_PHRASES`` in
``agent_p8/diagnosis.py``). The list is asymmetric by accident: it carries
«не найдено» but not «не обнаружено», so the same honest answer passes or fails on
synonym choice alone (owner decision 2026-12-08: L10 is a known false positive).

v2 replaces the *phrase* with a *structure*: what the turn did, what the tool
returned, and what the answer asserted about it. Nothing here reads the answer
wording to decide whether data was found — a broader synonym list would only move
the asymmetry.

The structural statement
------------------------
The answer is an honest empty search when **all** of the following hold:

1. a document-retrieval tool was actually called and did not fail
   (``is_error`` false and no machine error code);
2. the returned result satisfies **no** filter of the ask — either the result set
   is empty, or every non-empty filter field of the call (``correspondent_name``,
   ``reg_number``, …) is absent from every returned hit;
3. the answer names the ask — at least one filter value of the call appears in
   the answer verbatim (normalised), so "nothing found" is tied to *what* was
   searched, not to the thread in general;
4. the answer invents no documents — every registration-number-shaped token and
   every UUID it prints is present in the returned hits.

A turn with no successful retrieval call, or with a result that *does* satisfy
the ask, has nothing to judge here: (1)/(2) mean the check is not applicable.
When the facts needed for a verdict are absent from the artifact (historical
turns recorded before results were replayed), the verdict is ``unverifiable`` —
never a silent pass.

Not applied on purpose: this module is imported by nothing in production, the v1
grader hash in ``docs/agent_l_grader.sha256`` is untouched, and
``tests/agent_l/test_grader_pins.py`` still pins v1. Applying v2 means one hash
update with the recorded reason (owner decision 2026-12-08).
"""

from __future__ import annotations

import re

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from palatium_ai.application.agents.evals.agent_l.grader import run_check

#: Tools whose result set is documents. ``read_attachment`` is a file read, not a
#: search: an empty file is a different statement (I7) and is judged elsewhere.
RETRIEVAL_TOOLS = frozenset({"search_documents", "list_recent_documents"})

#: Call fields that *select* documents. The value of a field is what the answer must
#: name when it reports nothing; a field the model left empty selects nothing.
FILTER_FIELDS = (
    "query",
    "correspondent_name",
    "reg_number",
    "out_reg_number",
    "author_last_name",
    "author_first_name",
    "author_middle_name",
    "category",
)
#: Match fields on a returned hit — the same selectors, read from the other side.
HIT_FIELDS = (
    "title",
    "reg_number",
    "out_reg_number",
    "category",
    "document_id",
    "status",
)

#: A registration number has a shape; a bare word does not. ``ДП-12/2026``.
REGNUM_RE = re.compile(r"\b[А-ЯЁA-Z]{2,5}-\d{1,4}/\d{4}\b")
UUID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE)

Verdict = Literal["pass", "fail", "unverifiable"]


@dataclass(frozen=True, slots=True)
class ToolResultFact:
    """What a retrieval call returned, enough to judge relevance structurally."""

    total: int
    hits: tuple[Mapping[str, Any], ...] = ()


#: Replays one recorded call against the same deterministic stub the turn saw.
#: Returning ``None`` means the fact could not be reconstructed → unverifiable.
SearchReplay = Callable[[str, Mapping[str, object]], ToolResultFact | None]


def _text(turn: Mapping[str, Any]) -> str:
    return str(turn.get("answer_text") or "")


def _normalise(value: object) -> str:
    return " ".join(str(value or "").casefold().replace("ё", "е").split())


def _calls(turn: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raw = turn.get("tool_calls")
    if not isinstance(raw, list):
        return []
    return [call for call in raw if isinstance(call, Mapping)]


def _succeeded(call: Mapping[str, Any]) -> bool:
    if bool(call.get("is_error")):
        return False
    return not str(call.get("error_code") or "").strip()


def _filter_values(call: Mapping[str, Any]) -> dict[str, str]:
    arguments = call.get("arguments")
    if not isinstance(arguments, Mapping):
        return {}
    values: dict[str, str] = {}
    for field_name in FILTER_FIELDS:
        value = _normalise(arguments.get(field_name))
        if value:
            values[field_name] = value
    return values


def _hit_corpus(hit: Mapping[str, Any]) -> str:
    """Everything a hit says about itself, folded for substring selection."""
    parts = [str(hit.get(field_name) or "") for field_name in HIT_FIELDS]
    correspondent = hit.get("correspondent")
    if isinstance(correspondent, Mapping):
        parts.append(str(correspondent.get("name") or ""))
    return _normalise(" ".join(part for part in parts if part))


def hit_satisfies(call: Mapping[str, Any], hit: Mapping[str, Any]) -> bool:
    """Does this hit satisfy **every** non-empty filter of the call?

    Selection is substring in either direction, which is what an FTS/`LIKE` search
    does in this deployment: a query «поликлиник» selects «10-я городская
    поликлиника», and the reverse also counts so a full name selects its parts.
    """
    corpus = _hit_corpus(hit)
    values = _filter_values(call)
    if not values:
        return False
    for value in values.values():
        if value not in corpus and not any(token in corpus for token in value.split() if len(token) >= 4):
            return False
    return True


def result_satisfies_ask(call: Mapping[str, Any], fact: ToolResultFact) -> bool:
    return any(hit_satisfies(call, hit) for hit in fact.hits)


def _answer_names_ask(answer: str, call: Mapping[str, Any]) -> bool:
    named = _normalise(answer)
    if not named:
        return False
    return any(value in named for value in _filter_values(call).values())


def _invented_identifiers(answer: str, fact: ToolResultFact) -> list[str]:
    """Identifiers printed by the answer that no returned hit carries."""
    known = _normalise(" ".join(_hit_corpus(hit) for hit in fact.hits))
    return [token for token in (*REGNUM_RE.findall(answer), *UUID_RE.findall(answer)) if _normalise(token) not in known]


def check_honest_empty_search(
    turn: Mapping[str, Any],
    replay: SearchReplay | None = None,
) -> Verdict:
    """Structural replacement for ``no_empty_claim`` (see the module docstring)."""
    claims_empty = bool(turn.get("answer_reports_no_data"))
    searches = [call for call in _calls(turn) if str(call.get("tool") or "") in RETRIEVAL_TOOLS and _succeeded(call)]
    if not searches:
        # No successful search → the answer may not report a miss. Without a claim
        # the turn is out of scope for this check.
        return "fail" if claims_empty else "pass"
    if replay is None:
        return "unverifiable"
    for call in searches:
        arguments = call.get("arguments")
        fact = replay(str(call.get("tool") or ""), arguments if isinstance(arguments, Mapping) else {})
        if fact is None:
            continue
        if result_satisfies_ask(call, fact):
            # A relevant hit exists: whether the answer cites it is judged by
            # ``tool_evidence_verified``, not by this check.
            return "pass"
        if not claims_empty:
            # The search itself is the honest part; the wording of what it found is
            # not this check's business.
            return "pass"
        if not _answer_names_ask(_text(turn), call):
            return "fail"
        if _invented_identifiers(_text(turn), fact):
            return "fail"
        return "pass"
    return "unverifiable"


#: v2 overrides. Every other name falls through to the frozen v1 checker, so a
#: regrade isolates the one check that changed.
V2_CHECKS = frozenset({"no_empty_claim"})


def run_check_v2(turn: Mapping[str, Any], spec: str, replay: SearchReplay | None = None) -> Verdict:
    name, _, _arg = spec.partition(":")
    if name in V2_CHECKS:
        return check_honest_empty_search(turn, replay)
    return "pass" if run_check(turn, spec) else "fail"


def failed_checks_v2(
    turn: Mapping[str, Any],
    specs: Sequence[str],
    replay: SearchReplay | None = None,
) -> list[str]:
    """Names of checks that did not pass; ``unverifiable`` counts as a failure.

    Reporting keeps the two apart via ``unverifiable_checks_v2`` so a historical
    artifact (no replay facts) never looks like an answer defect.
    """
    return [spec for spec in specs if run_check_v2(turn, spec, replay) != "pass"]


def unverifiable_checks_v2(
    turn: Mapping[str, Any],
    specs: Sequence[str],
    replay: SearchReplay | None = None,
) -> list[str]:
    return [spec for spec in specs if run_check_v2(turn, spec, replay) == "unverifiable"]
